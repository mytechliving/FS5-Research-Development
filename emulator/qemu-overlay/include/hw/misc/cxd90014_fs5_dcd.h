/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef HW_MISC_CXD90014_FS5_DCD_H
#define HW_MISC_CXD90014_FS5_DCD_H

#include "hw/core/qdev.h"

/* Decoded pixels from a completed virtual VFX frame. */
typedef struct Cxd90014Fs5DcdFrame {
    const uint32_t *pixels;
    uint32_t width;
    uint32_t height;
} Cxd90014Fs5DcdFrame;

typedef bool (*Cxd90014Fs5DcdSource)(void *opaque, Cxd90014Fs5DcdFrame *frame);

void cxd90014_vph_set_fs5_dcd_source(DeviceState *dev,
                                    Cxd90014Fs5DcdSource source, void *opaque);

#endif
