/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Opt-in FS5 linked DMA delivery. Included after mdma_ch/mdma_update.
 * One descriptor (or one externally requested burst) per callback keeps guest
 * cycles bounded. The optional request input is not wired to a peripheral yet;
 * it does not synthesize RC completion, image data, or request signals. */

static bool mdma_linked_paced(MdmaState *s, int k)
{
    return s->paced_requests && ((mdma_ch(s, k)[4] >> 11) & 7) == 1;
}

static void mdma_linked_error(MdmaState *s, int k)
{
    mdma_ch(s, k)[4] &= ~1u;
    s->linked_active[k] = false;
    s->request_credit[k] = 0;
    s->err |= 1u << k;
    timer_del(s->linked_t[k]);
    mdma_update(s);
}

static void mdma_linked_step(MdmaState *s, int k)
{
    uint32_t *c = mdma_ch(s, k);
    uint32_t ctrl = c[3], next = c[2] & ~3u;
    unsigned sw = 1u << ((ctrl >> 18) & 7);
    unsigned dw = 1u << ((ctrl >> 21) & 7);
    unsigned count = ctrl & 0xfff;
    unsigned transferred = count;
    bool paced = mdma_linked_paced(s, k);
    uint8_t word[4], descriptor[16];

    if (!s->linked_active[k] || !(c[4] & 1) || (c[4] & (1u << 18))) {
        return;
    }
    /* Observed FS5 programs use aligned 32-bit words. Unequal widths need
     * a packing model and are rejected rather than silently copied. */
    if (sw > 4 || dw != sw || !count || (c[0] & (sw - 1)) ||
        (c[1] & (dw - 1))) {
        mdma_linked_error(s, k);
        return;
    }
    if (paced) {
        static const unsigned burst_words[8] = {1, 4, 8, 16, 32, 64, 128, 256};
        unsigned sb = (ctrl >> 12) & 7, db = (ctrl >> 15) & 7;

        if (sb != db) {
            mdma_linked_error(s, k);
            return;
        }
        if (!s->request_credit[k]) {
            return;
        }
        s->request_credit[k]--;
        transferred = MIN(count, burst_words[sb]);
    }
    uint32_t source = c[0], destination = c[1];
    for (unsigned i = 0; i < transferred; i++) {
        if (address_space_read(&address_space_memory, c[0],
                               MEMTXATTRS_UNSPECIFIED, word, sw) != MEMTX_OK ||
            address_space_write(&address_space_memory, c[1],
                                MEMTXATTRS_UNSPECIFIED, word, dw) != MEMTX_OK) {
            mdma_linked_error(s, k);
            return;
        }
        if (ctrl & (1u << 26)) {
            c[0] += sw;
        }
        if (ctrl & (1u << 27)) {
            c[1] += dw;
        }
    }
    trace_cxd_mdma_copy(k, source, destination, transferred * sw);
    c[3] = (ctrl & ~0xfffu) | (count - transferred);
    if (transferred < count) {
        if (s->request_credit[k]) {
            timer_mod(s->linked_t[k], qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
        }
        return;
    }
    if (ctrl & (1u << 31)) {
        s->status |= 1u << k;
    }
    if (!next) {
        c[4] &= ~1u;
        s->linked_active[k] = false;
        s->request_credit[k] = 0;
    } else {
        if (address_space_read(&address_space_memory, next,
                               MEMTXATTRS_UNSPECIFIED, descriptor,
                               sizeof(descriptor)) != MEMTX_OK) {
            mdma_linked_error(s, k);
            return;
        }
        for (int i = 0; i < 4; i++) {
            c[i] = ldl_le_p(descriptor + i * 4);
        }
        /* Scheduling quantum, not a hardware latency claim. */
        if (!paced || s->request_credit[k]) {
            timer_mod(s->linked_t[k], qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
        }
    }
    mdma_update(s);
}

/* Each rising edge grants one source/destination burst. This is an explicit
 * model input, not the unresolved FS5 peripheral-request mux. Quotas retain
 * unused edges while halted, but stop, reset, errors and terminal completion
 * discard them. A held-high pin must not create an unlimited transfer. */
static void mdma_burst_request(void *opaque, int k, int level)
{
    MdmaState *s = opaque;
    bool rising = level && !s->request_level[k];

    s->request_level[k] = !!level;
    if (!s->linked_descriptors || !s->paced_requests || !rising) {
        return;
    }
    if (s->request_credit[k] == UINT32_MAX) {
        mdma_linked_error(s, k);
        return;
    }
    s->request_credit[k]++;
    if (s->linked_active[k] && (mdma_ch(s, k)[4] & 1) &&
        !(mdma_ch(s, k)[4] & (1u << 18)) &&
        !timer_pending(s->linked_t[k])) {
        timer_mod(s->linked_t[k], qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1000);
    }
}

static void mdma_linked_timer(void *opaque)
{
    MdmaState *s = opaque;
    for (int k = 0; k < 8; k++) {
        if (s->linked_active[k] && !timer_pending(s->linked_t[k])) {
            mdma_linked_step(s, k);
        }
    }
}
