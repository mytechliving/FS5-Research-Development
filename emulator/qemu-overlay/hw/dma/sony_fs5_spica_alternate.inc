/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Alternate Spica byte transport experiment. Included by cxd90014_aif.c.
 * The FS5 route arms both AIF endpoints while suppressing the core start.
 * This model tests that handoff with opaque bytes and a data-gated IRQ. */

enum Fs5SpicaTransfer {
    FS5_SPICA_WAIT,
    FS5_SPICA_FAULT,
    FS5_SPICA_MOVED,
};

static bool fs5_spica_alternate_active(AifState *s)
{
    uint8_t mode[4];

    return s->fs5_spica_alt && (s->base == 0xf3811000 || s->base == 0xf3911000) &&
           address_space_read(&address_space_memory, s->base - 0x1000 + 0x34,
                              MEMTXATTRS_UNSPECIFIED, mode, sizeof(mode)) == MEMTX_OK &&
           ldl_le_p(mode) == 1;
}

static enum Fs5SpicaTransfer fs5_spica_transfer(AifState *s)
{
    const unsigned line_bytes = 3968, rows = 2160;
    const uint32_t span = line_bytes * rows;
    bool right = s->base == 0xf3911000;
    uint32_t in_control = R(CH(0)), out_control = R(CH(1));
    unsigned source = (in_control >> 16) & 0xf;
    unsigned destination = (out_control >> 16) & 0xf;
    uint8_t status[4];
    Fs5IibBus *bus = fs5_iib_bus();
    Fs5IibFrame *frame;

    if ((s->busy & 3) != 3) {
        return FS5_SPICA_WAIT;
    }
    if (!bus || s->busy != 3 ||
        (in_control & ~0xf0000) != 0x801 ||
        (out_control & ~0xf0000) != 0x801 ||
        (!right && (source != 2 || (destination != 3 && destination != 4))) ||
        (right && !((source == 3 && destination == 5) || (source == 5 && destination == 6))) ||
        R(CH(0) + 0x20) != 0x60000000 || R(CH(1) + 0x20) != 0x60000000 ||
        R(CH(0) + 0x24) != span || R(CH(1) + 0x24) != span ||
        R(CH(0) + 0x2c) || R(CH(1) + 0x2c) ||
        address_space_read(&address_space_memory, s->base - 0x1000 + 0x10,
                           MEMTXATTRS_UNSPECIFIED, status, sizeof(status)) != MEMTX_OK) {
        return FS5_SPICA_FAULT;
    }
    frame = &bus->slot[source];
    if (!frame->data || bus->slot[destination].data || (ldl_le_p(status) & 0x10)) {
        return FS5_SPICA_WAIT;
    }
    if (frame->line_bytes != line_bytes || frame->lines != rows ||
        g_bytes_get_size(frame->data) != span) {
        return FS5_SPICA_FAULT;
    }
    bus->slot[destination] = *frame;
    memset(frame, 0, sizeof(*frame));
    bus->transfers++;
    s->fs5_spica_jobs++;
    return FS5_SPICA_MOVED;
}
