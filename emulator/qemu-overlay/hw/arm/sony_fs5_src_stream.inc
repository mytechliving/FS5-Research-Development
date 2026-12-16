/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Experimental SRC0 strip transport, recovered from native v27 descriptors.
 * The CPU programs strip0. Each completed strip requests the next 30-word
 * packet through MDMA logical channel11 (unit1/channel3). Nine 4-word bursts
 * include the one-word next-budget descriptor. The identity executor is a
 * separate opt-in byte model; no physical pixel calibration is claimed.
 */
#define TYPE_FS5_SRC_STREAM "fs5-src-stream"
OBJECT_DECLARE_SIMPLE_TYPE(Fs5SrcStream, FS5_SRC_STREAM)

struct Fs5SrcStream {
    SysBusDevice parent_obj;
    MemoryRegion pig_mr, core_mr, command_mr;
    DeviceState *mdma;
    Object *aif;
    QEMUTimer *timer, *execute_timer;
    qemu_irq request_out;
    bool enabled, identity_executor, consumed_level;
    uint32_t pig[0x80/4], core[0x100/4], command[30];
    uint32_t remaining, received, waiting, fault;
    uint32_t request_count, command_count, consumed_count;
};

static void fs5_src_fault(Fs5SrcStream *s, uint32_t fault)
{
    s->fault = fault;
    timer_del(s->timer);
    timer_del(s->execute_timer);
}

static void fs5_src_clear(Fs5SrcStream *s)
{
    timer_del(s->timer);
    timer_del(s->execute_timer);
    s->remaining = s->received = s->waiting = s->fault = 0;
}

static void fs5_src_consumed(void *opaque, int n, int level)
{
    Fs5SrcStream *s = opaque;
    bool rising = level && !s->consumed_level;
    s->consumed_level = !!level;
    if (!s->enabled || !rising || s->fault) {
        return;
    }
    if (s->remaining || (s->received && !s->waiting)) {
        fs5_src_fault(s, 2);
        return;
    }
    s->waiting = s->received = 0;
    s->consumed_count++;
    if (s->core[4/4] & (1u << 19)) {
        if (s->pig[0x40/4] != 3 || s->pig[0x44/4] != 9) {
            fs5_src_fault(s, 1);
            return;
        }
        s->remaining = 9;
        timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
    } else if (s->pig[0x44/4]) {
        fs5_src_fault(s, 1);
    }
}

static void fs5_src_request(void *opaque)
{
    Fs5SrcStream *s = opaque;
    uint8_t data[4];
    uint32_t config;
    if (!s->remaining || s->waiting || s->fault) {
        return;
    }
    if (address_space_read(&address_space_memory, 0xf0103170,
                          MEMTXATTRS_UNSPECIFIED, data, 4) != MEMTX_OK) {
        fs5_src_fault(s, 4);
        return;
    }
    config = ldl_le_p(data);
    if (address_space_read(&address_space_memory, 0xf010300c,
                          MEMTXATTRS_UNSPECIFIED, data, 4) != MEMTX_OK ||
        (ldl_le_p(data) & 8)) {
        fs5_src_fault(s, 4);
        return;
    }
    if ((config & 1) && !(config & (1u << 18))) {
        if (((config >> 11) & 7) != 1) {
            fs5_src_fault(s, 4);
            return;
        }
        s->remaining--;
        s->request_count++;
        qemu_irq_pulse(s->request_out);
    }
    if (s->remaining) {
        timer_mod(s->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
    }
}

static bool fs5_src_write32(hwaddr address, uint32_t value)
{
    uint8_t data[4];
    stl_le_p(data, value);
    return address_space_write(&address_space_memory, address,
                                MEMTXATTRS_UNSPECIFIED, data, 4) == MEMTX_OK;
}

static void fs5_src_execute(void *opaque)
{
    Fs5SrcStream *s = opaque;
    /* These command-to-register fields are independently replayed through
     * original43B9FB20. Starting the next AIF pair is the model handshake.
     * All unsupported transform checks remain in the AIF identity executor. */
    static const uint32_t offsets[30] = {
        0x1200,0x1220,0x1224,0x1228,0x122c,
        0x1280,0x12a0,0x12a4,0x12a8,0x12ac,
        0x2004,0x200c,0x2010,0x2018,0x201c,0x2020,0x2024,
        0x2028,0x202c,0x2030,0x203c,0x2040,0x0018,0x2044,
        0xd024,0xd028,0xd02c,0xd030,0xd034,0,
    };
    if (!s->waiting || s->fault) {
        return;
    }
    if (!s->aif || !object_property_get_bool(s->aif, "fs5-identity-enabled", &error_abort)) {
        fs5_src_fault(s, 5);
        return;
    }
    for (unsigned i = 0; i < 29; i++) {
        uint32_t value = s->command[i];
        if (i == 0 || i == 5) {
            value &= ~1u;
        }
        if (!fs5_src_write32(0xf30a0000 + offsets[i], value)) {
            fs5_src_fault(s, 4);
            return;
        }
    }
    if (!fs5_src_write32(0xf30a1280, s->command[5] | 1) ||
        !fs5_src_write32(0xf30a2000, 1) ||
        !fs5_src_write32(0xf30a1200, s->command[0] | 1)) {
        fs5_src_fault(s, 4);
    }
}

static uint64_t fs5_src_pig_read(void *opaque, hwaddr off, unsigned size)
{
    return FS5_SRC_STREAM(opaque)->pig[off/4];
}
static void fs5_src_pig_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    Fs5SrcStream *s = opaque;
    s->pig[off/4] = value;
    if (off == 0 && (value & 0x303)) {
        fs5_src_clear(s);
    }
}
static uint64_t fs5_src_core_read(void *opaque, hwaddr off, unsigned size)
{
    return FS5_SRC_STREAM(opaque)->core[off/4];
}
static void fs5_src_core_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    FS5_SRC_STREAM(opaque)->core[off/4] = value;
}
static uint64_t fs5_src_command_read(void *opaque, hwaddr off, unsigned size)
{
    return FS5_SRC_STREAM(opaque)->command[off/4];
}
static void fs5_src_command_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    Fs5SrcStream *s = opaque;
    if (s->fault) {
        return;
    }
    if (!s->consumed_count || s->waiting || off != s->received*4 || s->received >= 30) {
        fs5_src_fault(s, 2);
        return;
    }
    s->command[s->received++] = value;
    if (s->received != 30) {
        return;
    }
    if (s->remaining || s->command[29] != 1 ||
        s->command[21] || s->command[23] ||
        ((s->command[10] & (1u << 19)) ? s->pig[0x44/4] != 9 : s->pig[0x44/4] != 0)) {
        fs5_src_fault(s, 3);
        return;
    }
    s->waiting = 1;
    s->command_count++;
    timer_del(s->timer);
    if (s->identity_executor) {
        /* Leave the command MMIO callback before programming the core bank.
         * QEMU rejects recursive access to this device's MemoryRegions. */
        timer_mod(s->execute_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
    }
}

#define FS5_SRC_OPS(name, length) \
static const MemoryRegionOps fs5_src_##name##_ops = { \
    .read = fs5_src_##name##_read, .write = fs5_src_##name##_write, \
    .endianness = DEVICE_LITTLE_ENDIAN, \
    .valid = { .min_access_size = 4, .max_access_size = 4 }, \
    .impl = { .min_access_size = 4, .max_access_size = 4 }, \
};
FS5_SRC_OPS(pig, 0x80)
FS5_SRC_OPS(core, 0x100)
FS5_SRC_OPS(command, 0x78)
#undef FS5_SRC_OPS

static void fs5_src_reset(DeviceState *dev)
{
    Fs5SrcStream *s = FS5_SRC_STREAM(dev);
    fs5_src_clear(s);
    memset(s->pig, 0, sizeof(s->pig));
    memset(s->core, 0, sizeof(s->core));
    memset(s->command, 0, sizeof(s->command));
    s->consumed_level = false;
    s->request_count = s->command_count = s->consumed_count = 0;
}
static void fs5_src_realize(DeviceState *dev, Error **errp)
{
    Fs5SrcStream *s = FS5_SRC_STREAM(dev);
    if (s->enabled && (!s->mdma ||
        !object_property_get_bool(OBJECT(s->mdma), "linked-descriptors", errp) ||
        !object_property_get_bool(OBJECT(s->mdma), "paced-requests", errp))) {
        error_setg(errp, "fs5-src-stream requires linked and paced MDMA");
    }
    if (s->identity_executor && !s->enabled) {
        error_setg(errp, "SRC identity executor requires enabled transport");
    }
}
static void fs5_src_instance_init(Object *obj)
{
    Fs5SrcStream *s = FS5_SRC_STREAM(obj);
    s->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, fs5_src_request, s);
    s->execute_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, fs5_src_execute, s);
    qdev_init_gpio_out_named(DEVICE(s), &s->request_out, "burst-request", 1);
    qdev_init_gpio_in_named(DEVICE(s), fs5_src_consumed, "stripe-consumed", 1);
#define SRC_INIT(name, length) \
    memory_region_init_io(&s->name##_mr, obj, &fs5_src_##name##_ops, s, "fs5-src-" #name, length); \
    sysbus_init_mmio(SYS_BUS_DEVICE(s), &s->name##_mr)
    SRC_INIT(pig,0x80); SRC_INIT(core,0x100); SRC_INIT(command,0x78);
#undef SRC_INIT
#define SRC_PROP(name, field) object_property_add_uint32_ptr(obj,name,&s->field,OBJ_PROP_FLAG_READ)
    SRC_PROP("remaining-requests",remaining); SRC_PROP("received-words",received);
    SRC_PROP("waiting-for-consumer",waiting); SRC_PROP("fault",fault);
    SRC_PROP("request-count",request_count); SRC_PROP("command-count",command_count);
    SRC_PROP("consumed-count",consumed_count);
#undef SRC_PROP
}
static const Property fs5_src_properties[] = {
    DEFINE_PROP_BOOL("enabled",Fs5SrcStream,enabled,false),
    DEFINE_PROP_BOOL("identity-executor",Fs5SrcStream,identity_executor,false),
};
static void fs5_src_class_init(ObjectClass *oc, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(oc);
    dc->realize = fs5_src_realize;
    device_class_set_legacy_reset(dc,fs5_src_reset);
    device_class_set_props(dc,fs5_src_properties);
}
static const TypeInfo fs5_src_type = {
    .name=TYPE_FS5_SRC_STREAM,.parent=TYPE_SYS_BUS_DEVICE,
    .instance_size=sizeof(Fs5SrcStream),.instance_init=fs5_src_instance_init,
    .class_init=fs5_src_class_init,
};
static void fs5_src_register_type(void) { type_register_static(&fs5_src_type); }
type_init(fs5_src_register_type)

static int fs5_src_find_aif(Object *child, void *opaque)
{
    Fs5SrcStream *s=opaque;
    if (object_dynamic_cast(child,"cxd90014-aif") &&
        object_property_get_uint(child,"base",&error_abort)==0xf30a1000) {
        s->aif=child;
        return 1;
    }
    return 0;
}

static void fs5_src_stream_init(A6KMachineState *board)
{
    DeviceState *dev=qdev_new(TYPE_FS5_SRC_STREAM);
    Fs5SrcStream *s=FS5_SRC_STREAM(dev);
    s->mdma=board->fs5_mdma[1];
    object_child_foreach_recursive(OBJECT(board),fs5_src_find_aif,s);
    object_property_add_child(OBJECT(board),"src-stream",OBJECT(dev));
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev),&error_fatal);
    if (s->enabled) {
        sysbus_mmio_map_overlap(SYS_BUS_DEVICE(dev),0,0xf30a0000,100);
        sysbus_mmio_map_overlap(SYS_BUS_DEVICE(dev),1,0xf30a2000,100);
        sysbus_mmio_map_overlap(SYS_BUS_DEVICE(dev),2,0xf30a9000,100);
        qdev_connect_gpio_out_named(dev,"burst-request",0,
            qdev_get_gpio_in_named(s->mdma,"burst-request",3));
    }
}
