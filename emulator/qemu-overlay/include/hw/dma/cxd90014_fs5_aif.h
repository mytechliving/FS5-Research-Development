/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef HW_DMA_CXD90014_FS5_AIF_H
#define HW_DMA_CXD90014_FS5_AIF_H

#include "hw/core/qdev.h"

typedef struct Cxd90014AifJob {
    uint32_t control;
    uint32_t address;
    uint32_t line_bytes;
    uint32_t line_gap;
    uint32_t lines;
    bool rectangular;
} Cxd90014AifJob;

typedef void (*Cxd90014AifFrame)(void *opaque, uint64_t group,
                                uint32_t active,
                                const Cxd90014AifJob *jobs);

void cxd90014_aif_set_frame_hook(DeviceState *dev, Cxd90014AifFrame frame,
                                void *opaque);

/* Host-side opaque IIB queues; no guest-visible fixture registers. */
void cxd90014_fs5_iib_create(Object *machine);
bool cxd90014_fs5_iib_publish(unsigned slot, uint8_t *data,
                              uint32_t line_bytes, uint32_t lines,
                              uint64_t sequence);

#endif
