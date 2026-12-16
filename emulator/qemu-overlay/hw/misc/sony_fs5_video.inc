/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * FS5 source selection, included by cxd90014_vph.c. The virtual sensor uses
 * the stock paired DCD configuration. The display-only test scene is the
 * fallback when the guest has no enabled YUV input. The native OSD is composed
 * over either source by VPH.
 */
#include "qapi/error.h"

void cxd90014_vph_set_fs5_dcd_source(DeviceState *dev,
                                    Cxd90014Fs5DcdSource source, void *opaque)
{
    VphState *s = CXD_VPH(dev);

    s->fs5_dcd_source = source;
    s->fs5_dcd_opaque = opaque;
}

/* FS5 VPH readers 51/56 (AIF indices 0/6) feed panel DCD banks 10/12.
 * The second window overlaps the first within the same compressed row.
 */
static bool fs5_dcd_panel_route(VphState *s, bool yuv_on, int channel)
{
    uint32_t left = R(AIF(0) + 0x20), right = R(AIF(6) + 0x20);
    uint32_t left_bytes = R(AIF(0) + 0x24), right_bytes = R(AIF(6) + 0x24);
    uint64_t pitch = (uint64_t)left_bytes + R(AIF(0) + 0x28);
    uint32_t lines = R(AIF(0) + 0x2c) + 1;
    uint32_t right_dcd[(0x48 - 0x18) / 4 + 1];

    if (!s->fs5_dcd_source || channel != 0 || !yuv_on ||
        !(R(0x144) & 1) || !(R(AIF(0)) & 2) || !(R(AIF(6)) & 2) ||
        !(R(0x2048) & 1) || R(0x2018) != 0 ||
        !left_bytes || !right_bytes || pitch > 16384 ||
        pitch != (uint64_t)right_bytes + R(AIF(6) + 0x28) ||
        left < 0x80028000 || right <= left || right - left >= left_bytes ||
        (uint64_t)(right - left) + right_bytes != pitch ||
        !lines || lines > 4096 || lines != R(AIF(6) + 0x2c) + 1 ||
        (uint64_t)left + pitch * lines > 0xc0000000ull ||
        R(0x2028) != left_bytes || R(0x202c) != lines) {
        return false;
    }

    /* Bank 12 is beyond the inherited VPH MMIO aperture. Its stock writes
     * live in the board's register backing, outside the VPH register array.
     */
    return address_space_read(&address_space_memory, 0xf3448018,
                              MEMTXATTRS_UNSPECIFIED, right_dcd,
                              sizeof(right_dcd)) == MEMTX_OK &&
           le32_to_cpu(right_dcd[0]) == 0 &&
           le32_to_cpu(right_dcd[(0x28 - 0x18) / 4]) == right_bytes &&
           le32_to_cpu(right_dcd[(0x2c - 0x18) / 4]) == lines &&
           (le32_to_cpu(right_dcd[(0x48 - 0x18) / 4]) & 1);
}

static void fs5_dcd_compose(VphState *s, uint32_t *dst,
                            uint32_t width, uint32_t height)
{
    Cxd90014Fs5DcdFrame frame;

    /* Virtual VFX supplies the decoded result of the paired DCD transfer.
     * Physical compressed memory is opaque to this device model.
     */
    if (!s->fs5_dcd_source(s->fs5_dcd_opaque, &frame)) {
        return;
    }
    for (uint32_t y = 0; y < height; y++) {
        const uint32_t *row = frame.pixels +
            (uint64_t)y * frame.height / height * frame.width;

        for (uint32_t x = 0; x < width; x++) {
            dst[(size_t)y * width + x] = row[(uint64_t)x * frame.width / width];
        }
    }
}

static bool fs5_video_native_yuv(VphState *s, bool enabled, int channel)
{
    uint32_t base = R(AIF(channel) + 0x20);
    uint32_t bytes = R(AIF(channel) + 0x24);
    uint32_t lines = R(AIF(channel) + 0x2c) + 1;

    return enabled && base && bytes && bytes <= 8192 && lines < 4096;
}

static bool fs5_video_active(VphState *s, bool yuv_on, int channel)
{
    return s->fs5_video_signal && channel == 0 && (R(0x144) & 3) &&
           !fs5_video_native_yuv(s, yuv_on, channel);
}

static void fs5_video_compose(VphState *s, uint32_t *dst,
                              uint32_t width, uint32_t height,
                              bool yuv_on, int channel)
{
    static const uint32_t bars[8] = {
        0xffbfbfbf, 0xffbfbf00, 0xff00bfbf, 0xff00bf00,
        0xffbf00bf, 0xffbf0000, 0xff0000bf, 0xff000000,
    };

    if (!fs5_video_active(s, yuv_on, channel)) {
        return;
    }
    /* Normalized coordinates make captures deterministic at any output size.
     * A moving square proves virtual frame progression; the colour/luma
     * gradients and checkerboard are a simulated scene, not camera pixels. */
    unsigned square_x = (s->frame * 3u) % 288;
    for (uint32_t y = 0; y < height; y++) {
        unsigned py = (uint64_t)y * 240 / height;
        for (uint32_t x = 0; x < width; x++) {
            unsigned px = (uint64_t)x * 320 / width;
            uint32_t pixel;
            if (s->fs5_color_bars) {
                pixel = bars[(uint64_t)x * 8 / width];
            } else if (py < 144) {
                unsigned r = 32 + px * 96 / 320;
                unsigned g = 64 + py * 112 / 144;
                unsigned b = 160 + px * 80 / 320;
                pixel = 0xff000000u | r << 16 | g << 8 | b;
            } else {
                unsigned level = ((px / 20 + py / 20) & 1) ? 88 : 144;
                pixel = 0xff000000u | level << 16 | (level + 24) << 8 |
                        (level / 2);
            }
            if (!s->fs5_color_bars && px >= square_x &&
                px < square_x + 32 && py >= 76 && py < 108) {
                pixel = 0xffffb040;
            }
            dst[(size_t)y * width + x] = pixel;
        }
    }
}

static bool fs5_video_get_bars(Object *obj, Error **errp)
{
    return CXD_VPH(obj)->fs5_color_bars;
}

static void fs5_video_set_bars(Object *obj, bool value, Error **errp)
{
    VphState *s = CXD_VPH(obj);

    if (value && !s->fs5_video_signal) {
        error_setg(errp, "simulated colour bars require fs5-video-signal=on");
        return;
    }
    s->fs5_color_bars = value;
    if (s->con) {
        vph_update(s);
    }
}

static char *fs5_video_get_source(Object *obj, Error **errp)
{
    VphState *s = CXD_VPH(obj);
    bool yuv_on = (R(0x144) & 1) ||
                  (!s->scan_without_arm && vph_panel_stage_running(s));

    if ((R(0x5100) & 0x17) == 0x11) {
        return g_strdup("panel-test");
    }
    if (fs5_dcd_panel_route(s, yuv_on, 0)) {
        Cxd90014Fs5DcdFrame frame;

        return g_strdup(s->fs5_dcd_source(s->fs5_dcd_opaque, &frame) ?
                        "sensor-dcd" : "dcd-awaiting-frame");
    }
    if (fs5_video_native_yuv(s, yuv_on, 0)) {
        return g_strdup("guest-yuv");
    }
    if (fs5_video_active(s, yuv_on, 0)) {
        return g_strdup(s->fs5_color_bars ? "simulated-bars" : "simulated-scene");
    }
    return g_strdup(s->fs5_video_signal ? "output-inactive" : "disabled");
}

static bool fs5_video_migration_needed(void *opaque)
{
    return CXD_VPH(opaque)->fs5_video_signal;
}

static const VMStateDescription vmstate_fs5_video = {
    .name = "cxd90014-vph/fs5-video",
    .version_id = 1,
    .minimum_version_id = 1,
    .needed = fs5_video_migration_needed,
    .fields = (const VMStateField[]) {
        VMSTATE_BOOL(fs5_color_bars, VphState),
        VMSTATE_END_OF_LIST()
    },
};
