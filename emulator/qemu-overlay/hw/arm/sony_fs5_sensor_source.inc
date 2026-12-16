/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Host-side linear RGB samples for an explicitly simulated FS5 sensor.
 * This helper does not perform DMA, signal completion, or alter guest state.
 * A zero-initialized source selects the chart. Successful loads replace the
 * owned pixel buffer; failed loads leave the previous source intact.
 */

typedef struct Fs5SensorSource {
    uint8_t *pixels;                 /* tightly packed RGB, NULL for chart */
    uint32_t width, height;
} Fs5SensorSource;

#define FS5_SENSOR_MAX_DIM 4096u
#define FS5_SENSOR_MAX_HEADER 65536u

typedef struct Fs5SensorPpmReader {
    FILE *file;
    size_t header_bytes;
    int delimiter;
} Fs5SensorPpmReader;

static int fs5_sensor_header_byte(Fs5SensorPpmReader *reader)
{
    if (reader->header_bytes >= FS5_SENSOR_MAX_HEADER) {
        return EOF;
    }
    reader->header_bytes++;
    return fgetc(reader->file);
}

static bool fs5_sensor_ppm_uint(Fs5SensorPpmReader *reader, uint32_t maximum,
                                bool last, uint32_t *result)
{
    uint32_t value = 0;
    int c;

    /* PPM comments and whitespace are allowed between header tokens. */
    for (;;) {
        c = fs5_sensor_header_byte(reader);
        if (c == EOF) {
            return false;
        }
        if (g_ascii_isspace(c)) {
            continue;
        }
        if (c != '#') {
            break;
        }
        do {
            c = fs5_sensor_header_byte(reader);
        } while (c != EOF && c != '\n');
        if (c == EOF) {
            return false;
        }
    }
    if (c < '0' || c > '9') {
        return false;
    }
    do {
        unsigned digit = c - '0';

        if (value > maximum / 10 ||
            (value == maximum / 10 && digit > maximum % 10)) {
            return false;
        }
        value = value * 10 + digit;
        c = fs5_sensor_header_byte(reader);
    } while (c >= '0' && c <= '9');

    if (!value || c == EOF) {
        return false;
    }
    if (c == '#' && !last) {
        do {
            c = fs5_sensor_header_byte(reader);
        } while (c != EOF && c != '\n');
    }
    if (c == EOF || !g_ascii_isspace(c)) {
        return false;
    }
    reader->delimiter = c;
    *result = value;
    return true;
}

static bool fs5_sensor_source_load(Fs5SensorSource *source, const char *spec,
                                   Error **errp)
{
    Fs5SensorSource loaded = { 0 };
    Fs5SensorPpmReader reader;
    struct stat st;
    uint32_t maximum;
    size_t bytes;
    FILE *file;
    int c, fd;

    if (!spec || (strcmp(spec, "chart") &&
                  !g_str_has_prefix(spec, "file:"))) {
        error_setg(errp, "FS5 sensor source must be 'chart' or 'file:PATH'");
        return false;
    }
    if (!strcmp(spec, "chart")) {
        g_free(source->pixels);
        *source = loaded;
        return true;
    }
    if (!spec[5]) {
        error_setg(errp, "FS5 sensor source file path is empty");
        return false;
    }
    fd = open(spec + 5, O_RDONLY | O_NONBLOCK | O_BINARY);
    if (fd < 0) {
        error_setg_errno(errp, errno, "Cannot open FS5 sensor source '%s'",
                         spec + 5);
        return false;
    }
    if (fstat(fd, &st) < 0) {
        error_setg_errno(errp, errno, "Cannot stat FS5 sensor source '%s'",
                         spec + 5);
        close(fd);
        return false;
    }
    /* Check before reading or allocating a potentially unbounded host file. */
    if (!S_ISREG(st.st_mode) || st.st_size < 0 ||
        (uint64_t)st.st_size >
        (uint64_t)FS5_SENSOR_MAX_DIM * FS5_SENSOR_MAX_DIM * 3 +
        FS5_SENSOR_MAX_HEADER) {
        error_setg(errp, "FS5 sensor source must be a bounded regular PPM file");
        close(fd);
        return false;
    }
    file = fdopen(fd, "rb");
    if (!file) {
        error_setg_errno(errp, errno, "Cannot read FS5 sensor source '%s'",
                         spec + 5);
        close(fd);
        return false;
    }
    reader = (Fs5SensorPpmReader) { .file = file };
    if (fs5_sensor_header_byte(&reader) != 'P' ||
        fs5_sensor_header_byte(&reader) != '6' ||
        (c = fs5_sensor_header_byte(&reader)) == EOF ||
        !g_ascii_isspace(c) ||
        !fs5_sensor_ppm_uint(&reader, FS5_SENSOR_MAX_DIM, false,
                            &loaded.width) ||
        !fs5_sensor_ppm_uint(&reader, FS5_SENSOR_MAX_DIM, false,
                            &loaded.height) ||
        !fs5_sensor_ppm_uint(&reader, 255, true, &maximum) || maximum != 255) {
        error_setg(errp, "FS5 sensor source requires binary P6 RGB PPM, "
                   "1..4096 pixels per dimension and maxval 255 "
                   "(header at most 64 KiB)");
        fclose(file);
        return false;
    }
    bytes = (size_t)loaded.width * loaded.height * 3;
    /* Recognize CRLF using the exact raster length. A lone CR followed by
     * a first pixel byte of LF must preserve that byte as image data. */
    if (reader.delimiter == '\r' &&
        (uint64_t)st.st_size == (uint64_t)reader.header_bytes + bytes + 1) {
        if (fs5_sensor_header_byte(&reader) != '\n') {
            error_setg(errp, "Invalid FS5 sensor source raster delimiter");
            fclose(file);
            return false;
        }
    }
    if ((uint64_t)st.st_size != (uint64_t)reader.header_bytes + bytes) {
        error_setg(errp, "FS5 sensor source must contain one complete PPM raster");
        fclose(file);
        return false;
    }
    loaded.pixels = g_try_malloc(bytes);
    if (!loaded.pixels) {
        error_setg(errp, "Cannot allocate %zu bytes for FS5 sensor source",
                   bytes);
        fclose(file);
        return false;
    }
    if (fread(loaded.pixels, 1, bytes, file) != bytes || ferror(file)) {
        error_setg(errp, "FS5 sensor source has a truncated or unreadable raster");
        g_free(loaded.pixels);
        fclose(file);
        return false;
    }
    if (fgetc(file) != EOF || ferror(file)) {
        error_setg(errp, "FS5 sensor source must contain exactly one PPM image");
        g_free(loaded.pixels);
        fclose(file);
        return false;
    }
    if (fclose(file) != 0) {
        error_setg_errno(errp, errno, "Cannot close FS5 sensor source '%s'",
                         spec + 5);
        g_free(loaded.pixels);
        return false;
    }
    g_free(source->pixels);
    *source = loaded;
    return true;
}

static void fs5_sensor_source_rgb(const Fs5SensorSource *source, uint32_t frame,
                                  uint32_t x, uint32_t y, uint32_t width,
                                  uint32_t height, uint8_t rgb[3])
{
    static const uint8_t patches[8][3] = {
        { 255, 255, 255 }, { 255, 255,   0 }, {   0, 255, 255 },
        {   0, 255,   0 }, { 255,   0, 255 }, { 255,   0,   0 },
        {   0,   0, 255 }, {   0,   0,   0 },
    };
    uint32_t sx, sy;

    memset(rgb, 0, 3);
    if (!width || !height) {
        return;
    }
    x = MIN(x, width - 1);
    y = MIN(y, height - 1);
    if (source && source->pixels && source->width && source->height) {
        sx = (uint64_t)x * source->width / width;
        sy = (uint64_t)y * source->height / height;
        memcpy(rgb, source->pixels + ((size_t)sy * source->width + sx) * 3, 3);
        return;
    }

    /* Code values are linear source samples, with no display transfer curve.
     * Top half: black-to-white ramp. Bottom half: eight colour patches. */
    sx = (uint64_t)x * 512 / width;
    sy = (uint64_t)y * 256 / height;
    if (sy < 128) {
        rgb[0] = rgb[1] = rgb[2] = width > 1 ?
            (uint64_t)x * 255 / (width - 1) : 128;
    } else {
        memcpy(rgb, patches[sx / 64], 3);
    }
    /* Small moving white marker with a black border, inside the ramp. */
    uint32_t marker = ((uint64_t)frame * 3) % 496;

    if (sx >= marker && sx < marker + 16 && sy >= 56 && sy < 72) {
        uint8_t value = (sx == marker || sx == marker + 15 ||
                         sy == 56 || sy == 71) ? 0 : 255;
        rgb[0] = rgb[1] = rgb[2] = value;
    }
}
