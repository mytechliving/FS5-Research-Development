/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Opt-in VFX simple-transfer hypothesis, observed stock HD/UHD shapes.
 * Native evidence: spica-vfx-control and vfx-first-fault captures20261205.
 * Identity of opaque bytes is an assumption, NOT calibrated Sony pixels.
 * Missing input and occupied output wait; unsupported jobs remain busy.
 */
static const uint32_t fs5_vfx_core_offsets[] = {
    0x1080, 0x1100, 0x1118, 0x2008, 0x2018,
    0x2024, 0x2028, 0x202c, 0x2030, 0x2034,
};

static bool fs5_vfx_read32(AifState *s, uint32_t offset, uint32_t *value)
{
    uint8_t bytes[4];
    if (address_space_read(&address_space_memory, s->base + offset,
            MEMTXATTRS_UNSPECIFIED, bytes, sizeof(bytes)) != MEMTX_OK) {
        *value = 0;
        return false;
    }
    *value = ldl_le_p(bytes);
    return true;
}

static char *fs5_vfx_fault_detail(Object *obj, Error **errp)
{
    AifState *s = CXD_AIF(obj);
    return g_strdup(s->fs5_vfx_fault_detail ? s->fs5_vfx_fault_detail : "{}");
}

static bool fs5_vfx_fail(AifState *s, uint32_t category, uint32_t offset,
                         uint32_t expected, uint32_t actual)
{
    GString *text;
    if (s->fs5_vfx_fault) {
        return false;
    }
    s->fs5_vfx_fault = category;
    text = g_string_new(NULL);
    g_string_append_printf(text,
        "{\"category\":%u,\"base\":%" PRIu64 ",\"offset\":%u,"
        "\"expected\":%u,\"actual\":%u,\"busy\":%u,"
        "\"virtual_ns\":%" PRId64 ",\"core\":{",
        category, s->base, offset, expected, actual, s->busy,
        qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL));
    for (unsigned i = 0; i < ARRAY_SIZE(fs5_vfx_core_offsets); i++) {
        uint32_t value;
        bool readable = fs5_vfx_read32(s, fs5_vfx_core_offsets[i], &value);
        g_string_append_printf(text, "%s\"0x%x\":{\"value\":%u,\"readable\":%s}",
            i ? "," : "", fs5_vfx_core_offsets[i], value, readable ? "true" : "false");
    }
    g_string_append(text, "},\"aif\":{");
    for (unsigned i = 0; i < ARRAY_SIZE(s->r); i++) {
        g_string_append_printf(text, "%s\"0x%x\":%u", i ? "," : "", i * 4, s->r[i]);
    }
    g_string_append(text, "}}");
    s->fs5_vfx_fault_detail = g_string_free(text, false);
    return false;
}

static bool fs5_vfx_enabled(Object *obj, Error **errp)
{
    return CXD_AIF(obj)->fs5_vfx_iib;
}

static void fs5_vfx_set(Object *obj, bool value, Error **errp)
{
    AifState *s = CXD_AIF(obj);
    if (!fs5_iib_bus() ||
        (s->base != 0xf3800000 && s->base != 0xf3900000) ||
        s->nch != 5 || s->busy || s->frame_hook || s->frame_sync ||
        s->m2m || s->lv_mode != LV_NONE) {
        error_setg(errp, "VFX IIB requires an idle FS5 VFX group without other pixel providers");
        return;
    }
    s->fs5_vfx_iib = value;
    s->fs5_vfx_fault = 0;
    g_clear_pointer(&s->fs5_vfx_fault_detail, g_free);
}

static bool fs5_vfx_transfer(AifState *s)
{
    Fs5IibBus *bus = fs5_iib_bus();
    bool right = s->base == 0xf3900000;
    unsigned src = right ? 6 : 3, dst = src + 1;
    unsigned alternate_src = right ? 5 : 4, alternate_dst = right ? 7 : 6;
    bool alternate = s->fs5_spica_alt &&
        R(CH(0)) == ((alternate_src << 16) | 0x803) &&
        R(CH(3)) == ((alternate_dst << 16) | 0x803);
    if (alternate) {
        src = alternate_src;
        dst = alternate_dst;
    }
    Fs5IibFrame *in = &bus->slot[src], *out = &bus->slot[dst];
    const uint32_t format = 0x01110111;
    uint32_t width, rows, line;
    const struct { uint32_t off, value; } cfg[] = {
        {0x1080, format}, {0x1100, 0x10000009}, {0x1118, 0},
        {0x2008, 0}, {0x2018, 0}, {0x2024, 1},
        {0x2030, 0}, {0x2034, 0},
    };
    const unsigned zero[] = {0x0c, 0x28, 0x30, 0x34, 0x38, 0x3c,
                              0x40, 0x44, 0x50, 0x54, 0x58, 0x5c};

    if (s->fs5_vfx_fault) {
        return false;
    }
    if (s->busy & ~9u) {
        return fs5_vfx_fail(s, 1, 0, 9, s->busy);
    }
    if (s->busy != 9) {
        return false;
    }
    for (unsigned i = 0; i < ARRAY_SIZE(cfg); i++) {
        uint32_t value;
        if (!fs5_vfx_read32(s, cfg[i].off, &value) || value != cfg[i].value) {
            return fs5_vfx_fail(s, 2, cfg[i].off, cfg[i].value, value);
        }
    }
    if (!fs5_vfx_read32(s, 0x2028, &width) ||
        (width != 1984 && (alternate || width != 1920))) {
        return fs5_vfx_fail(s, 2, 0x2028, 1984, width);
    }
    if (!fs5_vfx_read32(s, 0x202c, &rows) ||
        rows != (width == 1920 ? 540 : 2160)) {
        return fs5_vfx_fail(s, 2, 0x202c, width == 1920 ? 540 : 2160, rows);
    }
    line = width * 2;
    for (unsigned i = 0; i < 2; i++) {
        unsigned ch = i ? 3 : 0, selector = i ? dst : src;
        const struct { uint32_t off, value; } channel[] = {
            {0, (selector << 16) | 0x803}, {0x20, 0x60000000},
            {0x24, line}, {0x2c, rows - 1},
        };
        for (unsigned j = 0; j < ARRAY_SIZE(channel); j++) {
            unsigned off = CH(ch) + channel[j].off;
            if (R(off) != channel[j].value) {
                return fs5_vfx_fail(s, 3, off, channel[j].value, R(off));
            }
        }
        for (unsigned j = 0; j < ARRAY_SIZE(zero); j++) {
            if (R(CH(ch) + zero[j])) {
                return fs5_vfx_fail(s, 3, CH(ch) + zero[j], 0, R(CH(ch) + zero[j]));
            }
        }
    }
    if (!in->data || out->data) {
        return false;
    }
    if (in->line_bytes != line || in->lines != rows ||
        in->format != (alternate ? 0 : format) ||
        g_bytes_get_size(in->data) != (uint64_t)line * rows) {
        return fs5_vfx_fail(s, 4, 0, format, in->format);
    }
    /* Atomic ownership transfer, no conversion or resampling. */
    *out = *in;
    memset(in, 0, sizeof(*in));
    bus->transfers++;
    s->fs5_vfx_jobs++;
    s->fs5_vfx_bytes += (uint64_t)line * rows;
    return true;
}
