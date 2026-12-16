/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef HW_BLOCK_CXD90014_FS5_PARAMS_H
#define HW_BLOCK_CXD90014_FS5_PARAMS_H

/* FS5 stock nand.ko init_reg_param recovered at VA 0x3f045d4c from
 * saved RAM. Its module text matches the extracted stock module after
 * masking relocations. These are controller timings/configuration,
 * not camera identity or calibration data.
 */
static const uint32_t fs5_nand_init_regs[50] = {
    0, 0x1f4, 0x1f4, 0x1f4, 0x1f4, 1, 0, 0, 0,
    1, 1, 1, 1, 1, 0x1515, 0xb1a, 0x1a, 0xb, 0,
    0x40, 1, 0x1000, 0xe0, 0, 0, 0x820010, 0, 0, 0,
    7, 4, 1, 0x1a003, 0, 0xffff, 1, 0, 0, 0, 0x11,
    0x14013b, 0xffff, 0x2c, 0x101, 0x10, 1, 0x800,
    0x2e, 5, 0xea60,
};

#endif
