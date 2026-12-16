/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Experimental FS5 RC command transport. Included by sony_fs5_profile.inc.
 *
 * The native program proves 28-word packets and per-window burst budgets.
 * The receiver defaults to holding each pending command. An explicit dense
 * UHD option copies opaque bytes using the captured identity geometry.
 * Neither pathway models pixel arithmetic or a frame completion interrupt.
 * See Analysis/resize-native-start-contract-20261205.txt in the FS5 workspace.
 */

#include "hw/dma/cxd90014_fs5_aif.h"

#define TYPE_FS5_RC_STREAM "fs5-rc-stream"
OBJECT_DECLARE_SIMPLE_TYPE(Fs5RcStream, FS5_RC_STREAM)

#define FS5_RC_DENSE_PITCH 7680
#define FS5_RC_DENSE_WIDTH 3968
#define FS5_RC_DENSE_ROWS 2160
#define FS5_RC_DENSE_STRIPS 31

struct Fs5RcStream {
    SysBusDevice parent_obj;
    MemoryRegion pig_mr, rc_mr, command_mr;
    DeviceState *mdma;
    unsigned lane, mdma_channel;
    QEMUTimer *request_timer, *copy_timer;
    qemu_irq request_out;
    bool enabled, dense_copy, consumed_level;
    uint8_t *frame;
    hwaddr frame_source;
    uint32_t strip, frame_slot, frame_count;
    uint32_t pig[0x80 / 4], rc[0x100 / 4], command[28];
    uint32_t armed, remaining, received, waiting, fault, waiting_for_link;
    uint32_t request_count, command_count, consumed_count;
    uint32_t pig_write_count, pig_reset_count, rc_write_count;
};

enum {
    FS5_RC_BAD_BUDGET = 1,
    FS5_RC_BAD_ORDER,
    FS5_RC_UNSUPPORTED_PACKET,
    FS5_RC_BAD_CONTINUATION,
    FS5_RC_DMA_ERROR,
    FS5_RC_UNSUPPORTED_COPY,
};

static void fs5_rc_discard_frame(Fs5RcStream *s)
{
    timer_del(s->copy_timer);
    g_clear_pointer(&s->frame, g_free);
    s->strip = 0;
}

static void fs5_rc_fault(Fs5RcStream *s, uint32_t fault)
{
    s->fault = fault;
    s->armed = 0;
    s->waiting_for_link = 0;
    timer_del(s->request_timer);
    fs5_rc_discard_frame(s);
    qemu_log_mask(LOG_UNIMP, "fs5-rc-stream: stopped at unresolved/invalid "
                  "command transport state %u; no frame completion\n", fault);
}

static void fs5_rc_clear_transport(Fs5RcStream *s)
{
    timer_del(s->request_timer);
    fs5_rc_discard_frame(s);
    s->waiting_for_link = false;
    s->armed = s->remaining = s->received = s->waiting = s->fault = 0;
}

static void fs5_rc_begin_window(Fs5RcStream *s)
{
    uint32_t budget = s->pig[0x44 / 4];

    if (!budget || budget > 4096 || s->pig[0x40 / 4] != 2) {
        fs5_rc_fault(s, FS5_RC_BAD_BUDGET);
        return;
    }
    s->remaining = budget;
    s->received = 0;
    s->armed = 1;
    /* Scheduling quantum only; no claim about physical RC latency. */
    timer_mod(s->request_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
}

static void fs5_rc_request_timer(void *opaque)
{
    Fs5RcStream *s = opaque;
    uint8_t bytes[4];
    uint32_t config, errors;
    hwaddr channel_config = 0xf0103110 + 0x20 * s->mdma_channel;

    if (!s->armed || s->waiting || s->fault || !s->remaining) {
        return;
    }
    if (address_space_read(&address_space_memory, channel_config,
                           MEMTXATTRS_UNSPECIFIED, bytes, 4) != MEMTX_OK) {
        fs5_rc_fault(s, FS5_RC_DMA_ERROR);
        return;
    }
    config = ldl_le_p(bytes);
    if (address_space_read(&address_space_memory, 0xf010300c,
                           MEMTXATTRS_UNSPECIFIED, bytes, 4) != MEMTX_OK) {
        fs5_rc_fault(s, FS5_RC_DMA_ERROR);
        return;
    }
    errors = ldl_le_p(bytes);
    if (errors & (1u << s->mdma_channel)) {
        fs5_rc_fault(s, FS5_RC_DMA_ERROR);
        return;
    }
    /* The original setup writes the seed budget before enabling MDMA.
     * Also retain the window while MDMA is halted. Never queue stale credits
     * into a disabled channel. Native abort resets PIG as well as MDMA. */
    if ((config & 1) && !(config & (1u << 18))) {
        if (((config >> 11) & 7) != 1) {
            fs5_rc_fault(s, FS5_RC_DMA_ERROR);
            return;
        }
        if (s->waiting_for_link) {
            uint32_t next;

            /* At the frame boundary MDMA has already loaded the one-word
             * preamble. Its outgoing link can still point to an unpublished
             * descriptor. Hold the first credit before MDMA can latch it. */
            if (address_space_read(&address_space_memory, channel_config - 8,
                                   MEMTXATTRS_UNSPECIFIED, bytes, 4) != MEMTX_OK) {
                fs5_rc_fault(s, FS5_RC_DMA_ERROR);
                return;
            }
            next = ldl_le_p(bytes) & ~3u;
            if (next < 0x80000000 || next >= 0xc0000000 || (next & 0xF) ||
                address_space_read(&address_space_memory, (hwaddr)next + 12,
                                            MEMTXATTRS_UNSPECIFIED, bytes, 4) != MEMTX_OK) {
                fs5_rc_fault(s, FS5_RC_DMA_ERROR);
                return;
            }
            if (!(ldl_le_p(bytes) & 0xfff)) {
                timer_mod(s->request_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 10000);
                return;
            }
            s->waiting_for_link = false;
        }
        s->remaining--;
        s->request_count++;
        qemu_irq_pulse(s->request_out);
    }
    if (s->remaining) {
        timer_mod(s->request_timer,
                  qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
    }
}

static void fs5_rc_advance(Fs5RcStream *s)
{
    s->waiting = 0;
    s->consumed_count++;
    if (s->command[0x28 / 4] & (1u << 19)) {
        fs5_rc_begin_window(s);
    } else if (s->pig[0x44 / 4]) {
        fs5_rc_fault(s, FS5_RC_BAD_CONTINUATION);
    } else {
        s->armed = 0;
    }
}

static void fs5_rc_consumed(void *opaque, int n, int level)
{
    Fs5RcStream *s = opaque;
    bool rising = level && !s->consumed_level;

    s->consumed_level = !!level;
    if (s->enabled && !s->dense_copy && rising && s->waiting && !s->fault) {
        fs5_rc_advance(s);
    }
}

static bool fs5_rc_dense_packet(Fs5RcStream *s, uint32_t offset, uint32_t width)
{
    uint32_t lane_start = s->lane * (FS5_RC_DENSE_PITCH - FS5_RC_DENSE_WIDTH);
    bool last = s->strip == FS5_RC_DENSE_STRIPS - 1;
    uint32_t gap = FS5_RC_DENSE_PITCH - width;
    uint32_t geometry = ((width / 2) << 16) | FS5_RC_DENSE_ROWS;
    uint32_t output_control = (s->frame_slot << 16) | (last ? 0x803 : 0x2803);
    uint32_t edge = last ? 0x30100 : 0x100;
    const uint32_t expected[] = {
        0x2003, s->frame_source - 0x80000000 + lane_start + offset,
        width, gap, FS5_RC_DENSE_ROWS - 1,
        output_control, 0x60000000 + lane_start + offset,
        width, gap, FS5_RC_DENSE_ROWS - 1,
        0x48004b, 0x01000100, 0x01000100, 0x1000, 0x1000, 0, 0,
        geometry, geometry, 1, geometry, 0, (lane_start + offset) << 11,
        0, 0, edge, edge, 1,
    };

    return !memcmp(s->command, expected, sizeof(expected));
}

static void fs5_rc_copy_step(void *opaque)
{
    Fs5RcStream *s = opaque;
    uint32_t lane_start = s->lane * (FS5_RC_DENSE_PITCH - FS5_RC_DENSE_WIDTH);

    if (!s->waiting || s->fault) {
        return;
    }
    if (s->strip < FS5_RC_DENSE_STRIPS) {
        uint32_t offset = s->strip ? 8 + s->strip * 128 : 0;
        uint32_t width = s->strip ? MIN(128, FS5_RC_DENSE_WIDTH - offset) : 136;

        if (!s->strip) {
            hwaddr size = FS5_RC_DENSE_PITCH * FS5_RC_DENSE_ROWS;
            MemoryRegionSection region;
            bool ram;

            s->frame_slot = (s->command[5] >> 16) & 0xF;
            /* Both right-lane selectors occur in native QFHD programs.
             * Lock the destination for the rest of the assembled frame. */
            if ((!s->lane && s->frame_slot != 2) ||
                (s->lane && s->frame_slot != 3 && s->frame_slot != 5)) {
                fs5_rc_fault(s, FS5_RC_UNSUPPORTED_COPY);
                return;
            }
            if (s->command[1] < lane_start || s->command[1] >= 0x40000000) {
                fs5_rc_fault(s, FS5_RC_UNSUPPORTED_COPY);
                return;
            }
            s->frame_source = 0x80000000ull + s->command[1] - lane_start;
            region = memory_region_find(get_system_memory(), s->frame_source, size);
            ram = region.mr && memory_region_is_ram(region.mr) &&
                  int128_get64(region.size) == size;
            memory_region_unref(region.mr);
            if (!ram) {
                fs5_rc_fault(s, FS5_RC_DMA_ERROR);
                return;
            }
        }
        if (!fs5_rc_dense_packet(s, offset, width)) {
            fs5_rc_fault(s, FS5_RC_UNSUPPORTED_COPY);
            return;
        }
        if (!s->strip) {
            s->frame = g_malloc(FS5_RC_DENSE_WIDTH * FS5_RC_DENSE_ROWS);
        }
        for (unsigned row = 0; row < FS5_RC_DENSE_ROWS; row++) {
            hwaddr src = s->frame_source + row * FS5_RC_DENSE_PITCH + lane_start + offset;
            uint8_t *dst = s->frame + row * FS5_RC_DENSE_WIDTH + offset;

            if (address_space_read(&address_space_memory, src,
                                   MEMTXATTRS_UNSPECIFIED, dst, width) != MEMTX_OK) {
                fs5_rc_fault(s, FS5_RC_DMA_ERROR);
                return;
            }
        }
        s->strip++;
    }
    if (s->strip == FS5_RC_DENSE_STRIPS) {
        if (!cxd90014_fs5_iib_publish(s->frame_slot, s->frame, FS5_RC_DENSE_WIDTH,
                                    FS5_RC_DENSE_ROWS, (uint64_t)s->frame_count + 1)) {
            timer_mod(s->copy_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 10000);
            return;
        }
        s->frame = NULL;
        s->strip = 0;
        s->frame_count++;
        s->waiting_for_link = (s->command[10] & (1u << 19)) && s->pig[0x44 / 4] == 44;
    }
    fs5_rc_advance(s);
}

static uint64_t fs5_rc_pig_read(void *opaque, hwaddr off, unsigned size)
{
    return FS5_RC_STREAM(opaque)->pig[off / 4];
}

static void fs5_rc_pig_write(void *opaque, hwaddr off, uint64_t value,
                              unsigned size)
{
    Fs5RcStream *s = opaque;
    s->pig[off / 4] = value;
    if (off == 0 || off == 4 || off == 0x40 || off == 0x44) {
        s->pig_write_count++;
        if (s->pig_write_count <= 64 || !(s->pig_write_count & 0x3ff)) {
            info_report("fs5-rc-stream: native PIG write %u offset %03" HWADDR_PRIx
                        " value %08" PRIx32 " armed %u waiting %u commands %u",
                        s->pig_write_count, off, (uint32_t)value, s->armed,
                        s->waiting, s->command_count);
        }
    }
    if (off == 4 && (value & 0x202)) {
        /* FUN_43B9EACC(r1=0) writes through base+4; the native RC0 abort
         * path's captured reset-mask writes land at PIG+4. */
        s->pig_reset_count++;
        info_report("fs5-rc-stream: RC%u reset-mask write %u value %08" PRIx32
                    " waiting %u commands %u consumed %u",
                    s->lane, s->pig_reset_count, (uint32_t)value, s->waiting,
                    s->command_count, s->consumed_count);
        fs5_rc_clear_transport(s);
    }
}

static uint64_t fs5_rc_register_read(void *opaque, hwaddr off, unsigned size)
{
    return FS5_RC_STREAM(opaque)->rc[off / 4];
}

static void fs5_rc_register_write(void *opaque, hwaddr off, uint64_t value,
                                   unsigned size)
{
    Fs5RcStream *s = opaque;
    s->rc[off / 4] = value;
    if (off <= 4) {
        s->rc_write_count++;
        if (s->rc_write_count <= 64 || !(s->rc_write_count & 0x3ff)) {
            info_report("fs5-rc-stream: native RC write %u offset %03" HWADDR_PRIx
                        " value %08" PRIx32 " armed %u waiting %u commands %u",
                        s->rc_write_count, off, (uint32_t)value, s->armed,
                        s->waiting, s->command_count);
        }
    }
    if (off == 4 && (value & (1u << 19)) && !s->armed && !s->waiting &&
        !s->fault) {
        fs5_rc_begin_window(s);
    }
}

static uint64_t fs5_rc_command_read(void *opaque, hwaddr off, unsigned size)
{
    return FS5_RC_STREAM(opaque)->command[off / 4];
}

static void fs5_rc_command_write(void *opaque, hwaddr off, uint64_t value,
                                  unsigned size)
{
    Fs5RcStream *s = opaque;

    if (s->fault) {
        return;
    }
    if (!s->armed || s->waiting || off != s->received * 4) {
        fs5_rc_fault(s, FS5_RC_BAD_ORDER);
        return;
    }
    s->command[s->received++] = value;
    if (s->received != ARRAY_SIZE(s->command)) {
        return;
    }
    if (s->remaining || s->command[0x54 / 4] || s->command[0x60 / 4] ||
        s->command[0x6c / 4] != 1) {
        /* Restrict initial support to the observed packet shape. The direct
         * software paths do not establish these three hardware meanings. */
        fs5_rc_fault(s, FS5_RC_UNSUPPORTED_PACKET);
        return;
    }
    s->waiting = 1;
    s->command_count++;
    timer_del(s->request_timer);
    if (s->command_count <= 32) {
        char packet[ARRAY_SIZE(s->command) * 9 + 1];
        size_t used;

        used = g_snprintf(packet, sizeof(packet), "%08" PRIx32,
                          s->command[0]);
        for (size_t i = 1; i < ARRAY_SIZE(s->command) && used < sizeof(packet); i++) {
            int written = g_snprintf(packet + used, sizeof(packet) - used,
                                     " %08" PRIx32, s->command[i]);
            if (written < 0 || (size_t)written >= sizeof(packet) - used) {
                break;
            }
            used += written;
        }
        info_report("fs5-rc-stream: command %u pending; requests %u; next %u; "
                    "control %08x; input %08x; output %08x",
                    s->command_count, s->request_count, s->pig[0x44 / 4],
                    s->command[0x28 / 4], s->command[1], s->command[6]);
        info_report("fs5-rc-stream: command %u packet-words %s",
                    s->command_count, packet);
    }
    if (s->dense_copy) {
        timer_mod(s->copy_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
    }
}

#define FS5_RC_OPS(name) \
static const MemoryRegionOps fs5_rc_##name##_ops = { \
    .read = fs5_rc_##name##_read, .write = fs5_rc_##name##_write, \
    .endianness = DEVICE_LITTLE_ENDIAN, \
    .valid = { .min_access_size = 4, .max_access_size = 4 }, \
    .impl = { .min_access_size = 4, .max_access_size = 4 }, \
};
FS5_RC_OPS(pig)
FS5_RC_OPS(register)
FS5_RC_OPS(command)
#undef FS5_RC_OPS

static void fs5_rc_reset(DeviceState *dev)
{
    Fs5RcStream *s = FS5_RC_STREAM(dev);
    fs5_rc_clear_transport(s);
    memset(s->pig, 0, sizeof(s->pig));
    memset(s->rc, 0, sizeof(s->rc));
    memset(s->command, 0, sizeof(s->command));
    s->consumed_level = false;
    s->request_count = s->command_count = s->consumed_count = 0;
    s->frame_count = 0;
    s->pig_write_count = s->pig_reset_count = 0;
    s->rc_write_count = 0;
}

static void fs5_rc_realize(DeviceState *dev, Error **errp)
{
    Fs5RcStream *s = FS5_RC_STREAM(dev);
    if (s->dense_copy && !s->enabled) {
        error_setg(errp, "fs5-rc-stream dense-copy requires enabled=on");
        return;
    }
    if (s->enabled && (!s->mdma ||
        !object_property_get_bool(OBJECT(s->mdma), "linked-descriptors", errp) ||
        !object_property_get_bool(OBJECT(s->mdma), "paced-requests", errp))) {
        error_setg(errp, "fs5-rc-stream requires linked-descriptors and paced-requests");
    }
}

static void fs5_rc_instance_init(Object *obj)
{
    Fs5RcStream *s = FS5_RC_STREAM(obj);
    s->request_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, fs5_rc_request_timer, s);
    s->copy_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, fs5_rc_copy_step, s);
    qdev_init_gpio_out_named(DEVICE(s), &s->request_out, "burst-request", 1);
    qdev_init_gpio_in_named(DEVICE(s), fs5_rc_consumed, "command-consumed", 1);
    memory_region_init_io(&s->pig_mr, obj, &fs5_rc_pig_ops, s, "fs5-rc-pig", 0x80);
    memory_region_init_io(&s->rc_mr, obj, &fs5_rc_register_ops, s, "fs5-rc-registers", 0x100);
    memory_region_init_io(&s->command_mr, obj, &fs5_rc_command_ops, s, "fs5-rc-command", 0x70);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->pig_mr);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->rc_mr);
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->command_mr);
#define FS5_RC_OBSERVE(name, field) \
    object_property_add_uint32_ptr(obj, name, &s->field, OBJ_PROP_FLAG_READ)
    FS5_RC_OBSERVE("remaining-requests", remaining);
    FS5_RC_OBSERVE("received-words", received);
    FS5_RC_OBSERVE("waiting-for-consumer", waiting);
    FS5_RC_OBSERVE("fault", fault);
    FS5_RC_OBSERVE("request-count", request_count);
    FS5_RC_OBSERVE("command-count", command_count);
    FS5_RC_OBSERVE("consumed-count", consumed_count);
    FS5_RC_OBSERVE("copied-frames", frame_count);
    FS5_RC_OBSERVE("waiting-for-link", waiting_for_link);
#undef FS5_RC_OBSERVE
}

static const Property fs5_rc_properties[] = {
    DEFINE_PROP_BOOL("enabled", Fs5RcStream, enabled, false),
    DEFINE_PROP_BOOL("dense-copy", Fs5RcStream, dense_copy, false),
};

static void fs5_rc_finalize(Object *obj)
{
    Fs5RcStream *s = FS5_RC_STREAM(obj);

    fs5_rc_discard_frame(s);
    timer_del(s->request_timer);
    timer_free(s->copy_timer);
    timer_free(s->request_timer);
}

static void fs5_rc_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    dc->realize = fs5_rc_realize;
    device_class_set_legacy_reset(dc, fs5_rc_reset);
    device_class_set_props(dc, fs5_rc_properties);
}

static const TypeInfo fs5_rc_type = {
    .name = TYPE_FS5_RC_STREAM,
    .parent = TYPE_SYS_BUS_DEVICE,
    .instance_size = sizeof(Fs5RcStream),
    .instance_init = fs5_rc_instance_init,
    .instance_finalize = fs5_rc_finalize,
    .class_init = fs5_rc_class_init,
};

static void fs5_rc_register_type(void)
{
    type_register_static(&fs5_rc_type);
}
type_init(fs5_rc_register_type)

static void fs5_rc_stream_init(A6KMachineState *board)
{
    for (unsigned lane = 0; lane < 2; lane++) {
        DeviceState *dev = qdev_new(TYPE_FS5_RC_STREAM);
        Fs5RcStream *s = FS5_RC_STREAM(dev);
        hwaddr base = 0xf3880000 + lane * 0x100000;

        /* AV-CAM RC state+0x4c selects native MDMA channels 8 and 10.
         * This QEMU device exposes the second bank as local channels 0..7. */
        s->lane = lane;
        s->mdma_channel = 2 * lane;
        s->mdma = board->fs5_mdma[1];
        object_property_add_child(OBJECT(board), lane ? "rc-stream1" : "rc-stream",
                                  OBJECT(dev));
        sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
        if (s->enabled) {
            sysbus_mmio_map_overlap(SYS_BUS_DEVICE(dev), 0, base, 100);
            sysbus_mmio_map_overlap(SYS_BUS_DEVICE(dev), 1, base + 0x6000, 100);
            sysbus_mmio_map_overlap(SYS_BUS_DEVICE(dev), 2, base + 0xb000, 100);
            qdev_connect_gpio_out_named(dev, "burst-request", 0,
                qdev_get_gpio_in_named(s->mdma, "burst-request", s->mdma_channel));
            info_report("sony-fs5: experimental RC%u command stream; dense copy %s",
                        lane, s->dense_copy ? "enabled" : "disabled");
        }
    }
}
