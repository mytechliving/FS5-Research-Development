/* SPDX-License-Identifier: GPL-2.0-or-later */

/* Stock sircs.ko decodes pulse lengths and edge polarity from a receive
 * FIFO. Its 20-bit DVD2 cursor commands use category 0x45a, listed in
 * FS5 Backup property 0x007d0000. Wavelength and transmit are outside
 * this model. */
enum {
    FS5_IR_CONTROL = 0x00,
    FS5_IR_FIFO_STATUS = 0x10,
    FS5_IR_FIFO_DATA = 0x14,
    FS5_IR_IRQ_STATUS = 0x18,
    FS5_IR_IRQ_ENABLE = 0x1c,
    FS5_IR_RECEIVER = 0x20,
    FS5_IR_FRAME_BITS = 20,
    FS5_IR_FRAME_WORDS = 2 * FS5_IR_FRAME_BITS + 2,
    FS5_IR_REPEAT_MS = 45,
};

struct Fs5SircsState {
    MemoryRegion mmio;
    QEMUTimer *repeat;
    qemu_irq irq;
    uint32_t regs[(FS5_IR_RECEIVER + 4) / 4];
    uint32_t pulse[FS5_IR_FRAME_WORDS];
    unsigned int read_pos, write_pos;
    unsigned int held_key;
    uint32_t held_frame;
};

static bool fs5_ir_enabled(const struct Fs5SircsState *ir)
{
    return (ir->regs[FS5_IR_CONTROL / 4] & 0x40) &&
           (ir->regs[FS5_IR_IRQ_ENABLE / 4] & 1) &&
           (ir->regs[FS5_IR_RECEIVER / 4] & 1);
}

static void fs5_ir_update_irq(struct Fs5SircsState *ir)
{
    qemu_set_irq(ir->irq, fs5_ir_enabled(ir) && ir->read_pos < ir->write_pos);
}

static void fs5_ir_repeat(void *opaque)
{
    struct Fs5SircsState *ir = opaque;

    if (!ir->held_frame) {
        return;
    }

    if (fs5_ir_enabled(ir) && ir->read_pos == ir->write_pos) {
        /* Duration midpoints from sircs.ko .data+0x94. Bit 16 marks the
         * opposite edge, and the command arrives least significant bit first. */
        ir->read_pos = ir->write_pos = 0;
        ir->pulse[ir->write_pos++] = 0x60;
        for (unsigned int bit = 0; bit < FS5_IR_FRAME_BITS; bit++) {
            ir->pulse[ir->write_pos++] = 0x10010;
            ir->pulse[ir->write_pos++] = ir->held_frame & (1u << bit) ? 0x30 : 0x10;
        }
        ir->pulse[ir->write_pos++] = 0x10010;
        fs5_ir_update_irq(ir);
    }

    timer_mod(ir->repeat, qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL) +
              FS5_IR_REPEAT_MS);
}

static uint64_t fs5_ir_read(void *opaque, hwaddr off, unsigned int size)
{
    struct Fs5SircsState *ir = opaque;
    bool pending = ir->read_pos < ir->write_pos;
    uint32_t value;

    switch (off) {
    case FS5_IR_FIFO_STATUS:
        return pending ? 0 : 0x10;
    case FS5_IR_FIFO_DATA:
        if (!pending) {
            return 0;
        }
        value = ir->pulse[ir->read_pos++];
        fs5_ir_update_irq(ir);
        return value;
    case FS5_IR_IRQ_STATUS:
        return pending ? 2 : 0;
    default:
        return off < sizeof(ir->regs) ? ir->regs[off / 4] : 0;
    }
}

static void fs5_ir_write(void *opaque, hwaddr off, uint64_t value,
                         unsigned int size)
{
    struct Fs5SircsState *ir = opaque;

    switch (off) {
    case FS5_IR_FIFO_STATUS:
    case FS5_IR_FIFO_DATA:
        return;
    case FS5_IR_IRQ_STATUS:
        if (!value) {
            ir->read_pos = ir->write_pos = 0;
        }
        break;
    default:
        if (off < sizeof(ir->regs)) {
            ir->regs[off / 4] = value;
        }
        if (off == FS5_IR_CONTROL && !(value & 0x40)) {
            ir->read_pos = ir->write_pos = 0;
        }
        break;
    }
    fs5_ir_update_irq(ir);
}

static const MemoryRegionOps fs5_ir_ops = {
    .read = fs5_ir_read,
    .write = fs5_ir_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void fs5_ir_reset(struct Fs5SircsState *ir)
{
    timer_del(ir->repeat);
    memset(ir->regs, 0, sizeof(ir->regs));
    ir->read_pos = ir->write_pos = 0;
    ir->held_key = 0;
    ir->held_frame = 0;
    fs5_ir_update_irq(ir);
}

static void fs5_ir_key(struct Fs5SircsState *ir, unsigned int key,
                       bool down, uint32_t frame)
{
    if (down && ir->held_key != key) {
        ir->held_key = key;
        ir->held_frame = frame;
        fs5_ir_repeat(ir);
    } else if (!down && ir->held_key == key) {
        ir->held_key = 0;
        ir->held_frame = 0;
        timer_del(ir->repeat);
    }
}

enum {
    FS5_LADDER_THUMBNAIL,
    FS5_LADDER_DISPLAY,
    FS5_LADDER_MENU,
};

static void fs5_ladder_key(A6KMachineState *s, unsigned int button, bool down)
{
    static const uint16_t pressed[] = {
        [FS5_LADDER_THUMBNAIL] = (0x00 + 0x32) / 2,
        [FS5_LADDER_DISPLAY] = (0x38 + 0x9f) / 2,
        [FS5_LADDER_MENU] = (0xa5 + 0x110) / 2,
    };
    DeviceState *adc = s->adc[1];
    uint8_t mask = 1u << button;
    uint16_t level = cxd90014_adc_idle(adc, 4);

    if (down) {
        s->fs5_ladder_pressed |= mask;
    } else {
        s->fs5_ladder_pressed &= ~mask;
    }
    /* A shared ladder has one sample. Prefer the lowest band during
     * overlapping presses and restore any still-held button on release. */
    for (unsigned int i = 0; i < ARRAY_SIZE(pressed); i++) {
        if (s->fs5_ladder_pressed & (1u << i)) {
            level = pressed[i];
            break;
        }
    }
    cxd90014_adc_set(adc, 4, level);
}

/* ADC and GPIO rows come from FS5 v4.03 Backup property 0x01120000.
 * The firmware assigns the actions for ASSIGN2 and ASSIGN3. */
static void fs5_key_event(DeviceState *dev, QemuConsole *src, QemuInputEvent *evt)
{
    A6KMachineState *s = A6K_MACHINE(qdev_get_machine());
    int key = qemu_input_linux_to_qcode(evt->key.key);
    DeviceState *adc = s->adc[1];
    int channel;
    uint16_t pressed;

    switch (key) {
    case Q_KEY_CODE_M:
        fs5_ladder_key(s, FS5_LADDER_MENU, evt->key.down);
        return;
    case Q_KEY_CODE_D:
        fs5_ladder_key(s, FS5_LADDER_DISPLAY, evt->key.down);
        return;
    case Q_KEY_CODE_T:
        fs5_ladder_key(s, FS5_LADDER_THUMBNAIL, evt->key.down);
        return;
    case Q_KEY_CODE_RET:
        channel = 3;
        pressed = (0x38 + 0x9f) / 2;
        break;
    case Q_KEY_CODE_P: /* ASSIGN2, default Picture Profile */
        channel = 10;
        pressed = (0x38 + 0x9f) / 2;
        break;
    case Q_KEY_CODE_S: /* ASSIGN3, default Status Check */
        channel = 9;
        pressed = (0x116 + 0x193) / 2;
        break;
    case Q_KEY_CODE_R: /* START/STOP, active-low body GPIO0.10 */
        qemu_set_irq(qdev_get_gpio_in(s->gpio, 10), !evt->key.down);
        return;
    case Q_KEY_CODE_UP:
        fs5_ir_key(s->fs5_sircs, key, evt->key.down, 0x22d79);
        return;
    case Q_KEY_CODE_DOWN:
        fs5_ir_key(s->fs5_sircs, key, evt->key.down, 0x22d7a);
        return;
    case Q_KEY_CODE_LEFT:
        fs5_ir_key(s->fs5_sircs, key, evt->key.down, 0x22d7b);
        return;
    case Q_KEY_CODE_RIGHT:
        fs5_ir_key(s->fs5_sircs, key, evt->key.down, 0x22d7c);
        return;
    default:
        return;
    }
    cxd90014_adc_set(adc, channel, evt->key.down ? pressed :
                     cxd90014_adc_idle(adc, channel));
}

static const QemuInputHandler fs5_key_handler = {
    .name = "sony-fs5 controls",
    .mask = INPUT_EVENT_MASK_KEY,
    .event = fs5_key_event,
};

static void fs5_input_init(A6KMachineState *s, qemu_irq irq)
{
    struct Fs5SircsState *ir = g_new0(struct Fs5SircsState, 1);

    s->fs5_sircs = ir;
    ir->irq = irq;
    ir->repeat = timer_new_ms(QEMU_CLOCK_VIRTUAL, fs5_ir_repeat, ir);
    memory_region_init_io(&ir->mmio, OBJECT(s), &fs5_ir_ops, ir,
                          "fs5.sircs", 0x1000);
    memory_region_add_subregion_overlap(get_system_memory(), 0xf2400000,
                                        &ir->mmio, 0);
    qemu_input_handler_activate(qemu_input_handler_register(NULL, &fs5_key_handler));
}
