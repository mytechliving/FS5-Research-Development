/* SPDX-License-Identifier: GPL-2.0-or-later */
/* FS5 virtual sensor and camera image-bus path. Included by the FS5 board. */

#include "hw/dma/cxd90014_fs5_aif.h"
#include "hw/misc/cxd90014_fs5_dcd.h"
#include "qapi/error.h"
#include "sony_fs5_sensor_source.inc"

enum {
    FS5_SENSOR_WIDTH = 384,
    FS5_SENSOR_HEIGHT = 216,
    FS5_SENSOR_GAMMA_POINTS = 96,
    FS5_SENSOR_LINEAR_LEVELS = 2048,
    FS5_AIF_IIB = 0x800,
    FS5_AIF_IIB_SLOT = 0xF0000,
    FS5_AIF_IIB_ADDRESS = 0x60000000,
};

typedef struct Fs5SensorPipeline {
    Fs5SensorSource source;
    uint32_t frame;
    uint32_t reported_input_address[2][8];
    uint8_t reported_input_count[2];
    uint32_t line_bytes[2];
    uint32_t preview_frame;
    int64_t preview_time;
    bool ready[2], vfx_preview;
    uint8_t luma[FS5_SENSOR_HEIGHT][FS5_SENSOR_WIDTH];
    uint32_t rgb[FS5_SENSOR_WIDTH * FS5_SENSOR_HEIGHT];
    uint32_t preview[FS5_SENSOR_WIDTH * FS5_SENSOR_HEIGHT];
} Fs5SensorPipeline;

/* CC2 uses a firmware-selected number of knots in each gamma region. */
static void fs5_sensor_gamma(uint8_t lut[FS5_SENSOR_LINEAR_LEVELS])
{
    static const uint16_t starts[] = {0, 8, 16, 32, 64, 128, 256, 512, 1024};
    static const uint8_t order[] = {1, 0, 3, 2, 5, 4, 7, 6, 8};
    uint32_t words[FS5_SENSOR_GAMMA_POINTS];
    uint32_t settings[ARRAY_SIZE(starts)];
    unsigned counts[ARRAY_SIZE(starts)];
    unsigned total = 0, point = 0;
    int x0 = 0, y0 = 0;

    for (unsigned i = 0; i < FS5_SENSOR_LINEAR_LEVELS; i++) {
        lut[i] = i >> 3;
    }
    if (address_space_read(&address_space_memory, 0xf3215494,
                           MEMTXATTRS_UNSPECIFIED, settings,
                           sizeof(settings)) != MEMTX_OK ||
        address_space_read(&address_space_memory, 0xf3215300,
                           MEMTXATTRS_UNSPECIFIED, words,
                           sizeof(words)) != MEMTX_OK) {
        return;
    }
    for (unsigned i = 0; i < ARRAY_SIZE(starts); i++) {
        unsigned exponent = le32_to_cpu(settings[order[i]]);

        if (exponent > 6) {
            return;
        }
        counts[i] = 1u << exponent;
        if (counts[i] > 2 * MAX(starts[i], 8)) {
            return;
        }
        total += counts[i];
    }
    if (total != FS5_SENSOR_GAMMA_POINTS || !le32_to_cpu(words[total - 1])) {
        return;
    }
    for (unsigned s = 0; s < ARRAY_SIZE(starts); s++) {
        unsigned step = 2 * MAX(starts[s], 8) / counts[s];

        for (unsigned i = 1; i <= counts[s]; i++) {
            int x1 = CLAMP(2 * (int)starts[s] + (int)(i * step) - 1,
                           x0, FS5_SENSOR_LINEAR_LEVELS - 1);
            int y1 = (uint16_t)le32_to_cpu(words[point++]);

            for (int x = x0; x < x1; x++) {
                int v = y0 + ((y1 - y0) * (x - x0)) / (x1 - x0);

                /* Convert the simulated 11-bit intensity only at output. */
                lut[x] = MIN(v >> 3, 255);
            }
            x0 = x1;
            y0 = y1;
        }
    }
    memset(lut + x0, MIN(y0 >> 3, 255), FS5_SENSOR_LINEAR_LEVELS - x0);
}

static void fs5_sensor_matrix(int16_t matrix[9])
{
    uint32_t words[9] = {0};
    bool programmed = false;

    if (address_space_read(&address_space_memory, 0xf321550c,
                           MEMTXATTRS_UNSPECIFIED, words, sizeof(words)) ==
        MEMTX_OK) {
        for (unsigned i = 0; i < ARRAY_SIZE(words); i++) {
            matrix[i] = (int16_t)le32_to_cpu(words[i]);
            programmed |= matrix[i] != 0;
        }
    }
    if (!programmed) {
        memset(matrix, 0, 9 * sizeof(*matrix));
        matrix[0] = matrix[4] = matrix[8] = 1024;
    }
}

/* A 2x2 Bayer cell supplies R, Gr, Gb, B from the virtual optical image.
 * Box reconstruction and linear scaling provide a functional ISP model.
 * The stock firmware supplies the color matrix and gamma curve.
 */
static void fs5_sensor_capture(Fs5SensorPipeline *s)
{
    static const uint8_t cfa[] = {0, 1, 1, 2};
    int16_t matrix[9];
    uint8_t lut[FS5_SENSOR_LINEAR_LEVELS];

    fs5_sensor_matrix(matrix);
    fs5_sensor_gamma(lut);
    s->frame++;
    for (unsigned y = 0; y < FS5_SENSOR_HEIGHT; y++) {
        for (unsigned x = 0; x < FS5_SENSOR_WIDTH; x++) {
            int raw[3] = {0};
            int rgb[3];

            for (unsigned i = 0; i < ARRAY_SIZE(cfa); i++) {
                uint8_t optical[3];

                fs5_sensor_source_rgb(&s->source, s->frame,
                                      2 * x + (i & 1), 2 * y + (i >> 1),
                                      2 * FS5_SENSOR_WIDTH,
                                      2 * FS5_SENSOR_HEIGHT, optical);
                raw[cfa[i]] += optical[cfa[i]];
            }
            raw[0] *= 8;
            raw[1] *= 4;
            raw[2] *= 8;
            for (unsigned c = 0; c < 3; c++) {
                const int16_t *row = &matrix[3 * c];
                int v = (row[0] * raw[0] + row[1] * raw[1] +
                         row[2] * raw[2]) / 1024;

                rgb[c] = lut[CLAMP(v, 0, FS5_SENSOR_LINEAR_LEVELS - 1)];
            }
            s->luma[y][x] = (77 * rgb[0] + 150 * rgb[1] +
                             29 * rgb[2] + 128) >> 8;
            s->rgb[y * FS5_SENSOR_WIDTH + x] = 0xff000000u |
                rgb[0] << 16 | rgb[1] << 8 | rgb[2];
        }
    }
}

static bool fs5_sensor_matches_iib(const Cxd90014AifJob *job, unsigned lane)
{
    return (job->control & FS5_AIF_IIB) &&
           ((job->control & FS5_AIF_IIB_SLOT) >> 16) == lane &&
           job->address == FS5_AIF_IIB_ADDRESS && job->line_bytes && job->lines;
}

static bool fs5_sensor_write_luma(Fs5SensorPipeline *s, unsigned lane,
                                  const Cxd90014AifJob *job)
{
    uint64_t pitch = (uint64_t)job->line_bytes + job->line_gap;
    uint64_t span;
    hwaddr address;
    MemoryRegionSection section;
    bool ram;
    g_autofree uint8_t *row = NULL;
    uint32_t left, width;

    if (job->control & FS5_AIF_IIB || !job->rectangular ||
        !job->line_bytes || job->line_bytes > 8192 || !job->lines ||
        job->lines > 4096 || pitch > 32768 || job->address < 0x28000) {
        return false;
    }
    span = (job->lines - 1) * pitch + job->line_bytes;
    if (span > 32 * MiB || (uint64_t)job->address + span > 1 * GiB) {
        return false;
    }
    address = 0x80000000ull + job->address;
    section = memory_region_find(get_system_memory(), address, span);
    ram = section.mr && memory_region_is_ram(section.mr) &&
          int128_get64(section.size) == span;
    memory_region_unref(section.mr);
    if (!ram) {
        return false;
    }

    s->line_bytes[lane] = job->line_bytes;
    left = s->line_bytes[0] ? s->line_bytes[0] : job->line_bytes;
    width = left + (s->line_bytes[1] ? s->line_bytes[1] : job->line_bytes);
    row = g_malloc(job->line_bytes);
    for (unsigned y = 0; y < job->lines; y++) {
        const uint8_t *source = s->luma[y * FS5_SENSOR_HEIGHT / job->lines];
        unsigned offset = lane ? left : 0;

        for (unsigned x = 0; x < job->line_bytes; x++) {
            row[x] = source[(x + offset) * FS5_SENSOR_WIDTH / width];
        }
        if (address_space_write(&address_space_memory, address + y * pitch,
                                MEMTXATTRS_UNSPECIFIED, row,
                                job->line_bytes) != MEMTX_OK) {
            return false;
        }
    }
    return true;
}

static void fs5_sensor_cam_frame(void *opaque, uint64_t base, uint32_t active,
                                 const Cxd90014AifJob *jobs)
{
    Fs5SensorPipeline *s = opaque;
    unsigned lane = base == 0xf3102000;

    if (!(active & (1u << 4)) || !fs5_sensor_matches_iib(&jobs[4], lane)) {
        return;
    }
    if (!lane || !s->frame) {
        fs5_sensor_capture(s);
    }
    s->ready[lane] = true;
}

static void fs5_sensor_rc_frame(void *opaque, uint64_t base, uint32_t active,
                                const Cxd90014AifJob *jobs)
{
    Fs5SensorPipeline *s = opaque;
    unsigned lane = base == 0xf3981000;

    if ((active & 3) != 3 || !s->ready[lane] ||
        !fs5_sensor_matches_iib(&jobs[0], lane) ||
        !fs5_sensor_write_luma(s, lane, &jobs[1])) {
        return;
    }
    for (unsigned i = 0; i < s->reported_input_count[lane]; i++) {
        if (s->reported_input_address[lane][i] == jobs[1].address) {
            return;
        }
    }
    if (s->reported_input_count[lane] < ARRAY_SIZE(s->reported_input_address[lane])) {
        s->reported_input_address[lane][s->reported_input_count[lane]++] =
            jobs[1].address;
        info_report("sony-fs5: sensor IIB %u -> RC luma DMA bus 0x%08x, "
                    "%u bytes + %u gap x %u lines", lane, jobs[1].address,
                    jobs[1].line_bytes, jobs[1].line_gap, jobs[1].lines);
    }
}

static void fs5_sensor_vfx_frame(void *opaque, uint64_t base, uint32_t active,
                                 const Cxd90014AifJob *jobs)
{
    Fs5SensorPipeline *s = opaque;

    /* The stock VFX monitor job reads IIB slot 3 and writes slot 4. */
    if ((active & 9) != 9 || !s->ready[0] || !s->ready[1] ||
        !fs5_sensor_matches_iib(&jobs[0], 3) ||
        !fs5_sensor_matches_iib(&jobs[3], 4) ||
        jobs[0].line_bytes != jobs[3].line_bytes ||
        jobs[0].lines != jobs[3].lines) {
        return;
    }
    if (s->preview_frame != s->frame) {
        memcpy(s->preview, s->rgb, sizeof(s->preview));
        s->preview_frame = s->frame;
        s->preview_time = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
    }
}

static bool fs5_sensor_dcd_frame(void *opaque, Cxd90014Fs5DcdFrame *frame)
{
    Fs5SensorPipeline *s = opaque;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

    /* Expire the frame if the camera/VFX path stops supplying live input. */
    if (!s->preview_frame || now < s->preview_time ||
        now - s->preview_time > 150 * SCALE_MS) {
        return false;
    }
    *frame = (Cxd90014Fs5DcdFrame) {
        .pixels = s->preview,
        .width = FS5_SENSOR_WIDTH,
        .height = FS5_SENSOR_HEIGHT,
    };
    return true;
}

static void fs5_sensor_connect_panel(Fs5SensorPipeline *sensor, DeviceState *vph)
{
    cxd90014_vph_set_fs5_dcd_source(vph, fs5_sensor_dcd_frame, sensor);
}

static void fs5_sensor_attach(Fs5SensorPipeline *sensor, DeviceState *aif,
                              uint64_t base)
{
    switch (base) {
    case 0xf3002000:
    case 0xf3102000:
        cxd90014_aif_set_frame_hook(aif, fs5_sensor_cam_frame, sensor);
        break;
    case 0xf3881000:
    case 0xf3981000:
        cxd90014_aif_set_frame_hook(aif, fs5_sensor_rc_frame, sensor);
        break;
    case 0xf3800000:
        if (sensor->vfx_preview) {
            cxd90014_aif_set_frame_hook(aif, fs5_sensor_vfx_frame, sensor);
        }
        break;
    }
}

static void fs5_sensor_reset(Fs5SensorPipeline *s)
{
    s->frame = 0;
    s->preview_frame = 0;
    memset(s->reported_input_address, 0, sizeof(s->reported_input_address));
    memset(s->reported_input_count, 0, sizeof(s->reported_input_count));
    memset(s->line_bytes, 0, sizeof(s->line_bytes));
    memset(s->ready, 0, sizeof(s->ready));
}
