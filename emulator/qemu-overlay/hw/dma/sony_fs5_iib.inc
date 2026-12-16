/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Opaque full-frame IIB transport hypothesis. Included by cxd90014_aif.c.
 * No Sony packing, filter, sensor or codec is implemented here. The twelve
 * selectors come from native AIF control fields; one frame per slot and
 * atomic ownership transfer are deliberately conservative model choices.
 * Host fixtures are explicitly separate from native frame production.
 */
#include "qemu/error-report.h"

#define TYPE_FS5_IIB "sony-fs5-iib"
#define FS5_IIB_SLOTS 12
#define FS5_IIB_LIMIT (128 * MiB)
#define FS5_IIB_HEADER 40

typedef struct Fs5IibFrame {
    GBytes *data;
    uint32_t line_bytes, lines, format;
    uint64_t sequence;
} Fs5IibFrame;

typedef struct Fs5IibBus {
    SysBusDevice parent_obj;
    Fs5IibFrame slot[FS5_IIB_SLOTS];
    uint64_t resident, fixture_frames, transfers;
    uint32_t selected_slot;
} Fs5IibBus;

OBJECT_DECLARE_SIMPLE_TYPE(Fs5IibBus, FS5_IIB)

static Fs5IibBus *fs5_iib_bus(void)
{
    Object *obj = object_resolve_path("/machine/iib", NULL);
    return obj ? FS5_IIB(obj) : NULL;
}

/* Publish a complete opaque frame. On backpressure the producer retains data. */
bool cxd90014_fs5_iib_publish(unsigned slot, uint8_t *data,
                              uint32_t line_bytes, uint32_t lines,
                              uint64_t sequence)
{
    Fs5IibBus *bus = fs5_iib_bus();
    uint64_t size = (uint64_t)line_bytes * lines;

    if (!bus || slot >= FS5_IIB_SLOTS || bus->slot[slot].data ||
        !size || size > FS5_IIB_LIMIT - bus->resident) {
        return false;
    }
    bus->slot[slot] = (Fs5IibFrame) {
        .data = g_bytes_new_take(data, size),
        .line_bytes = line_bytes,
        .lines = lines,
        .sequence = sequence,
    };
    bus->resident += size;
    return true;
}

/* Host-only fixture file: magic FS5IIB1\0; LE32 slot, line bytes, rows,
 * opaque format token; LE64 sequence and payload length; exact payload.
 * Loading can never replace an occupied slot. Drain uses exclusive create.
 */
static void fs5_iib_fixture_load(Object *obj, const char *path, Error **errp)
{
    Fs5IibBus *bus = FS5_IIB(obj);
    uint8_t header[FS5_IIB_HEADER];
    g_autofree uint8_t *data = NULL;
    uint32_t slot, line, rows;
    uint64_t size;
    FILE *file = fopen(path, "rb");

    if (!file) {
        error_setg_errno(errp, errno, "IIB fixture open");
        return;
    }
    if (fread(header, 1, sizeof(header), file) != sizeof(header) ||
        memcmp(header, "FS5IIB1\0", 8)) {
        error_setg(errp, "Invalid IIB fixture header");
        goto done;
    }
    slot = ldl_le_p(header + 8);
    line = ldl_le_p(header + 12);
    rows = ldl_le_p(header + 16);
    size = ldq_le_p(header + 32);
    if (slot >= FS5_IIB_SLOTS || !line || line > 32768 ||
        !rows || rows > 8192 || size != (uint64_t)line * rows ||
        size > 32 * MiB || size > FS5_IIB_LIMIT - bus->resident ||
        bus->slot[slot].data) {
        error_setg(errp, "Invalid, oversized or occupied IIB fixture slot");
        goto done;
    }
    data = g_try_malloc(size);
    if (!data || fread(data, 1, size, file) != size ||
        fgetc(file) != EOF || ferror(file)) {
        error_setg(errp, "IIB fixture must contain exactly its declared payload");
        goto done;
    }
    bus->slot[slot] = (Fs5IibFrame) {
        .data = g_bytes_new_take(g_steal_pointer(&data), size),
        .line_bytes = line, .lines = rows,
        .format = ldl_le_p(header + 20),
        .sequence = ldq_le_p(header + 24),
    };
    bus->resident += size;
    bus->fixture_frames++;
done:
    fclose(file);
}

static void fs5_iib_fixture_drain(Object *obj, const char *path, Error **errp)
{
    Fs5IibBus *bus = FS5_IIB(obj);
    Fs5IibFrame *frame;
    uint8_t header[FS5_IIB_HEADER] = "FS5IIB1";
    gsize size;
    const void *data;
    FILE *file;
    bool ok;

    if (bus->selected_slot >= FS5_IIB_SLOTS ||
        !bus->slot[bus->selected_slot].data) {
        error_setg(errp, "Selected IIB slot is empty or invalid");
        return;
    }
    frame = &bus->slot[bus->selected_slot];
    data = g_bytes_get_data(frame->data, &size);
    stl_le_p(header + 8, bus->selected_slot);
    stl_le_p(header + 12, frame->line_bytes);
    stl_le_p(header + 16, frame->lines);
    stl_le_p(header + 20, frame->format);
    stq_le_p(header + 24, frame->sequence);
    stq_le_p(header + 32, size);
    file = fopen(path, "wbx");
    if (!file) {
        error_setg_errno(errp, errno, "Exclusive IIB fixture output open");
        return;
    }
    ok = fwrite(header, 1, sizeof(header), file) == sizeof(header) &&
         fwrite(data, 1, size, file) == size;
    if (fclose(file)) {
        ok = false;
    }
    if (!ok) {
        error_setg(errp, "IIB fixture output failed; frame retained");
        return;
    }
    g_bytes_unref(frame->data);
    memset(frame, 0, sizeof(*frame));
    bus->resident -= size;
}

static char *fs5_iib_state(Object *obj, Error **errp)
{
    Fs5IibBus *bus = FS5_IIB(obj);
    GString *result = g_string_new("[");

    for (unsigned i = 0; i < FS5_IIB_SLOTS; i++) {
        Fs5IibFrame *f = &bus->slot[i];
        if (i) {
            g_string_append(result, ",");
        }
        g_string_append_printf(result,
            "{\"slot\":%u,\"bytes\":%zu,\"line_bytes\":%u,"
            "\"lines\":%u,\"format\":%u,\"sequence\":%" PRIu64 "}",
            i, f->data ? g_bytes_get_size(f->data) : 0,
            f->line_bytes, f->lines, f->format, f->sequence);
    }
    g_string_append(result, "]");
    return g_string_free(result, false);
}

static void fs5_iib_reset(DeviceState *dev)
{
    Fs5IibBus *bus = FS5_IIB(dev);
    for (unsigned i = 0; i < FS5_IIB_SLOTS; i++) {
        g_clear_pointer(&bus->slot[i].data, g_bytes_unref);
    }
    memset(bus->slot, 0, sizeof(bus->slot));
    bus->resident = bus->fixture_frames = bus->transfers = 0;
    bus->selected_slot = 0;
}

static void fs5_iib_init(Object *obj)
{
    Fs5IibBus *bus = FS5_IIB(obj);
    object_property_add_str(obj, "fixture-load", NULL, fs5_iib_fixture_load);
    object_property_add_str(obj, "fixture-drain", NULL, fs5_iib_fixture_drain);
    object_property_add_str(obj, "slots", fs5_iib_state, NULL);
    object_property_add_uint32_ptr(obj, "selected-slot", &bus->selected_slot, OBJ_PROP_FLAG_READWRITE);
    object_property_add_uint64_ptr(obj, "resident-bytes", &bus->resident, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "fixture-frames", &bus->fixture_frames, OBJ_PROP_FLAG_READ);
    object_property_add_uint64_ptr(obj, "transfers", &bus->transfers, OBJ_PROP_FLAG_READ);
}

static void fs5_iib_finalize(Object *obj)
{
    fs5_iib_reset(DEVICE(obj));
}

static void fs5_iib_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);
    dc->user_creatable = false;
    device_class_set_legacy_reset(dc, fs5_iib_reset);
}

static const TypeInfo fs5_iib_info = {
    .name = TYPE_FS5_IIB,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Fs5IibBus),
    .instance_init = fs5_iib_init,
    .instance_finalize = fs5_iib_finalize,
    .class_init = fs5_iib_class_init,
};

void cxd90014_fs5_iib_create(Object *machine)
{
    DeviceState *dev = qdev_new(TYPE_FS5_IIB);
    object_property_add_child(machine, "iib", OBJECT(dev));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
}
