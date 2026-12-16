/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Experimental byte-preserving SRC mode, included by cxd90014_aif.c.
 *
 * Native v4.03 SDF trace v24 establishes this register configuration and
 * address generator, not hardware pixel values. The identity transform is
 * a model assumption. No YC decoding, scaling or sample-depth conversion.
 * Enable explicitly via QOM on the idle F30A1000 instance after boot. A
 * rejected job stays busy without writes or a fabricated success interrupt.
 */
#include "qemu/error-report.h"

static bool fs5_identity_enabled(Object *obj, Error **errp)
{
    return CXD_AIF(obj)->fs5_identity;
}

static void fs5_identity_set(Object *obj, bool enabled, Error **errp)
{
    AifState *s = CXD_AIF(obj);
    Object *machine = object_resolve_path("/machine", NULL);

    if (!machine || strcmp(object_get_typename(machine), "sony-fs5-machine") ||
        s->base != 0xf30a1000 || s->nch != 2 || s->busy ||
        s->m2m || s->frame_sync || s->frame_hook || s->lv_mode != LV_NONE) {
        error_setg(errp, "FS5 identity mode requires idle F30A1000 without other pixel providers");
        return;
    }
    s->fs5_identity = enabled;
    s->fs5_identity_fault = 0;
}

static bool fs5_identity_register(hwaddr at, uint32_t expected)
{
    uint8_t bytes[4];
    return address_space_read(&address_space_memory, at,
                              MEMTXATTRS_UNSPECIFIED, bytes, sizeof(bytes)) ==
           MEMTX_OK && ldl_le_p(bytes) == expected;
}

static bool fs5_identity_copy(AifState *s)
{
    uint32_t line = R(CH(0) + 0x24), lines = R(CH(0) + 0x2c) + 1;
    uint32_t out_line = R(CH(1) + 0x24);
    uint64_t pitch = (uint64_t)line + R(CH(0) + 0x28);
    uint64_t out_pitch = (uint64_t)out_line + R(CH(1) + 0x28);
    uint32_t src = R(CH(0) + 0x20), dst = R(CH(1) + 0x20);
    uint64_t size = (uint64_t)out_line * lines;
    uint64_t src_span, dst_span;
    uint32_t width = line / 2, out_width = out_line / 2;
    uint8_t bytes[4];
    uint32_t control, phase, crop;
    bool continuation, striped;
    Object *stream = object_resolve_path("/machine/src-stream", NULL);
    g_autofree uint8_t *data = NULL;

    if (s->fs5_identity_fault) {
        return false;
    }
    if (s->busy != 3) {
        return false; /* Wait for both channels; the next start rearms timer. */
    }
    if ((R(CH(0)) & ~2u) != 0x2001 ||
        (R(CH(1)) & ~0x2002u) != 1 ||
        ((R(CH(0)) ^ R(CH(1))) & 2) ||
        !line || line > 16384 || line % 8 || !lines || lines > 8192 ||
        !out_line || out_line > line || out_line % 8 ||
        pitch != out_pitch || pitch > 65536 || size > 64 * MiB ||
        R(CH(1) + 0x2c) != lines - 1) {
        s->fs5_identity_fault = 1;
        return false;
    }
    for (unsigned ch = 0; ch < 2; ch++) {
        static const unsigned zero[] = {0x30, 0x34, 0x38, 0x3c,
                                        0x40, 0x44, 0x50, 0x54, 0x58, 0x5c};
        for (unsigned i = 0; i < ARRAY_SIZE(zero); i++) {
            if (R(CH(ch) + zero[i])) {
                s->fs5_identity_fault = 1;
                return false;
            }
        }
    }
    if (address_space_read(&address_space_memory, 0xf30a2004,
            MEMTXATTRS_UNSPECIFIED, bytes, 4) != MEMTX_OK) {
        s->fs5_identity_fault = 2;
        return false;
    }
    control = ldl_le_p(bytes);
    continuation = !!(control & (1u << 19));
    if (address_space_read(&address_space_memory, 0xf30a2020,
            MEMTXATTRS_UNSPECIFIED, bytes, 4) != MEMTX_OK) {
        s->fs5_identity_fault = 2;
        return false;
    }
    phase = ldl_le_p(bytes);
    crop = phase / 0x1000 * 2;
    if ((control & ~(1u << 19)) != 0x00c0000a ||
        (phase != 0 && phase != 0x4000) || crop + out_line > line ||
        continuation != !!(R(CH(1)) & 0x2000)) {
        s->fs5_identity_fault = 2;
        return false;
    }
    striped = continuation || crop || line != out_line || pitch != line;
    if (striped && (!stream ||
        !object_property_get_bool(stream, "enabled", &error_abort) ||
        !object_property_get_bool(stream, "identity-executor", &error_abort) ||
        object_property_get_uint(stream, "fault", &error_abort))) {
        s->fs5_identity_fault = 5;
        return false;
    }
    /* Original v27 strip prefix gives unity scale with integer phase and
     * overlap. Interpreting that phase as a byte crop is still a model
     * assumption. The coefficient-bank fields remain01000100, not width. */
    const struct { uint32_t offset, value; } required[] = {
        {0x2000, 1},
        {0x200c, 0x01000100}, {0x2010, 0x01000100},
        {0x2018, 0x1000}, {0x201c, 0x1000}, {0x2024, 0},
        {0x2028, width << 16 | lines}, {0x202c, out_width << 16 | lines},
        {0x2030, 1}, {0x2034, 0}, {0x2038, 0},
        {0x203c, width << 16 | lines}, {0x2040, 0}, {0x2044, 0},
        {0xd024, 1}, {0xd028, width}, {0xd02c, lines},
        {0xd030, 0}, {0xd034, 0},
    };
    for (unsigned i = 0; i < ARRAY_SIZE(required); i++) {
        if (!fs5_identity_register(0xf30a0000 + required[i].offset,
                                    required[i].value)) {
            s->fs5_identity_fault = 2;
            return false;
        }
    }
    /* FS5 has 1 GiB DDR, with these bus offsets mapped at 80000000.
     * Exclude overlap and overflow before touching either surface. */
    src_span = (lines - 1) * pitch + line;
    dst_span = (lines - 1) * out_pitch + out_line;
    if ((uint64_t)src + src_span > 0x40000000 ||
        (uint64_t)dst + dst_span > 0x40000000 ||
        ((uint64_t)src < (uint64_t)dst + dst_span &&
         (uint64_t)dst < (uint64_t)src + src_span)) {
        s->fs5_identity_fault = 3;
        return false;
    }
    data = g_try_malloc(size);
    if (!data) {
        s->fs5_identity_fault = 4;
        return false;
    }
    for (uint32_t y = 0; y < lines; y++) {
        if (address_space_read(&address_space_memory,
                0x80000000ULL + src + y * pitch + crop, MEMTXATTRS_UNSPECIFIED,
                data + (uint64_t)y * out_line, out_line) != MEMTX_OK) {
            s->fs5_identity_fault = 4;
            return false;
        }
    }
    for (uint32_t y = 0; y < lines; y++) {
        if (address_space_write(&address_space_memory,
                0x80000000ULL + dst + y * out_pitch, MEMTXATTRS_UNSPECIFIED,
                data + (uint64_t)y * out_line, out_line) != MEMTX_OK) {
            s->fs5_identity_fault = 4;
            return false;
        }
    }
    s->fs5_identity_jobs++;
    s->fs5_identity_bytes += size;
    info_report("fs5-aif-identity: copied %" PRIu64 " bytes, bus %08x -> %08x; model assumption",
                size, src, dst);
    if (striped) {
        if (continuation) {
            /* Internal strip boundary: no frame status or interrupt yet.
             * The next packet explicitly starts the next AIF pair. */
            for (unsigned ch = 0; ch < 2; ch++) {
                R(CH(ch)) &= ~1u;
                R(CH(ch) + 4) &= ~0x80000000u;
            }
            s->busy = 0;
        }
        qemu_irq_pulse(qdev_get_gpio_in_named(DEVICE(stream), "stripe-consumed", 0));
        if (object_property_get_uint(stream, "fault", &error_abort)) {
            s->fs5_identity_fault = 5;
            return false;
        }
    }
    return !continuation;
}
