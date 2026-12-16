/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Minimal CXD90014 PCIe root controller, empty by default.
 * Register contracts come from the FS5 stock kernel pcie_ctl_start,
 * pcie_ctl_linkstart and pcie_ctl_cfg_read. This models local PLL readiness
 * and unsuccessful configuration transactions. The explicit Beaune option
 * attaches the separately implemented transport; it does not claim codec boot.
 */

#include "sony_fs5_beaune.inc"

static uint32_t fs5_pcie_mask(unsigned size)
{
    return UINT32_MAX >> (32 - 8 * size);
}

static uint64_t fs5_pcie_local_read(void *opaque, hwaddr off, unsigned size)
{
    A6KMachineState *s = opaque;
    hwaddr word = off & ~3;
    uint32_t value = s->fs5_pcie_local[word / 4];

    if (s->fs5_beaune_enabled && off < 0x100) {
        return pci_host_config_read_common(s->fs5_pcie_bridge, off, 0x100, size);
    }
    if (word == 0x1000) {
        /* Root mode (bit31), controller running (bit0): local PLL ready.
         * The guest's endpoint mode is intentionally unsupported. */
        value &= ~0x40000000u;
        if ((value & 0x80000001u) == 0x80000001u) {
            value |= 0x40000000u;
        }
    } else if (word == 0x844) {
        /* An attached transport supplies a link, independently of MIPS boot.
         * The default empty root has no physical data link. */
        value = s->fs5_beaune_enabled &&
                !s->fs5_beaune->platform_perst_asserted ? 0x40 : 0;
    }
    return (value >> (8 * (off & 3))) & fs5_pcie_mask(size);
}

static void fs5_pcie_local_write(void *opaque, hwaddr off,
                                 uint64_t value, unsigned size)
{
    A6KMachineState *s = opaque;
    hwaddr word = off & ~3;
    uint32_t mask = fs5_pcie_mask(size) << (8 * (off & 3));
    uint32_t bits = (uint32_t)value << (8 * (off & 3));
    uint32_t previous = s->fs5_pcie_local[word / 4];

    if (s->fs5_beaune_enabled && off < 0x100) {
        pci_host_config_write_common(s->fs5_pcie_bridge, off, 0x100, value, size);
        return;
    }
    if (word == 0x844 || word == 0) {
        return; /* read-only link status and unknown root identity */
    }
    if (word == 0x1000) {
        mask &= ~0x40000000u; /* PLL-ready is hardware-owned */
    }
    s->fs5_pcie_local[word / 4] =
        (s->fs5_pcie_local[word / 4] & ~mask) | (bits & mask);
    if (s->fs5_beaune_enabled && word == 0x408 &&
        ((previous ^ s->fs5_pcie_local[word / 4]) & 1)) {
        bool bridge_asserted = pci_get_word(s->fs5_pcie_bridge->config +
                                           PCI_BRIDGE_CONTROL) &
                               PCI_BRIDGE_CTL_BUS_RESET;
        fs5_beaune_platform_perst(s->fs5_beaune,
                                  s->fs5_pcie_local[word / 4] & 1,
                                  bridge_asserted);
    }
}

static uint64_t fs5_pcie_remap_read(void *opaque, hwaddr off, unsigned size)
{
    A6KMachineState *s = opaque;
    return (s->fs5_pcie_remap[off / 4] >> (8 * (off & 3))) &
           fs5_pcie_mask(size);
}

static void fs5_pcie_remap_write(void *opaque, hwaddr off,
                                 uint64_t value, unsigned size)
{
    A6KMachineState *s = opaque;
    uint32_t mask = fs5_pcie_mask(size) << (8 * (off & 3));
    uint32_t bits = ((uint32_t)value << (8 * (off & 3))) & mask;

    if ((off & ~3) == 0x800) {
        s->fs5_pcie_remap[off / 4] &= ~bits; /* transaction abort W1C */
    } else {
        s->fs5_pcie_remap[off / 4] =
            (s->fs5_pcie_remap[off / 4] & ~mask) | bits;
    }
}

static uint64_t fs5_pcie_config_read(void *opaque, hwaddr off, unsigned size)
{
    A6KMachineState *s = opaque;
    if (s->fs5_beaune_enabled && off < 0x100 &&
        s->fs5_pcie_remap[0x200 / 4] == 0x100) {
        return pci_host_config_read_common(PCI_DEVICE(s->fs5_beaune),
                                            off, 0x100, size);
    }
    s->fs5_pcie_remap[0x800 / 4] |= 0x200;
    return fs5_pcie_mask(size); /* no selected downstream function */
}

static void fs5_pcie_config_write(void *opaque, hwaddr off,
                                  uint64_t value, unsigned size)
{
    A6KMachineState *s = opaque;
    if (s->fs5_beaune_enabled && off < 0x100 &&
        s->fs5_pcie_remap[0x200 / 4] == 0x100) {
        pci_host_config_write_common(PCI_DEVICE(s->fs5_beaune),
                                     off, 0x100, value, size);
        return;
    }
    s->fs5_pcie_remap[0x800 / 4] |= 0x200;
}

#define FS5_PCIE_OPS(name) \
    static const MemoryRegionOps fs5_pcie_##name##_ops = { \
        .read = fs5_pcie_##name##_read, \
        .write = fs5_pcie_##name##_write, \
        .endianness = DEVICE_LITTLE_ENDIAN, \
        .valid = { .min_access_size = 1, .max_access_size = 4 }, \
        .impl = { .min_access_size = 1, .max_access_size = 4 }, \
    }
FS5_PCIE_OPS(local);
FS5_PCIE_OPS(remap);
FS5_PCIE_OPS(config);
#undef FS5_PCIE_OPS

static void fs5_pcie_reset(void *opaque)
{
    A6KMachineState *s = opaque;
    memset(s->fs5_pcie_local, 0, sizeof(s->fs5_pcie_local));
    memset(s->fs5_pcie_remap, 0, sizeof(s->fs5_pcie_remap));
    /* No unverified Sony PCI identity is fabricated. */
    s->fs5_pcie_local[0] = UINT32_MAX;
}

static int fs5_pcie_map_irq(PCIDevice *dev, int pin)
{
    return (PCI_SLOT(dev->devfn) + pin) & 3;
}

static void fs5_pcie_set_irq(void *opaque, int pin, int level)
{
    A6KMachineState *s = opaque;
    qemu_set_irq(s->fs5_pcie_irq[pin], level);
}

static void fs5_pcie_attach_beaune(A6KMachineState *s)
{
    DeviceState *host = qdev_new("fs5-pcie-host");
    PCIHostState *h = PCI_HOST_BRIDGE(host);
    PCIDevice *bridge, *dev;
    sysbus_realize_and_unref(SYS_BUS_DEVICE(host), &error_fatal);
    h->bus = pci_register_root_bus(host, "fs5.pcie", fs5_pcie_set_irq,
                                   fs5_pcie_map_irq, s, get_system_memory(),
                                   get_system_io(), 0, 4, TYPE_PCI_BUS);
    /* Generic QEMU bridge identity explicitly denotes an emulated root,
     * not an unverified Sony host-controller PCI identity. */
    bridge = pci_new(0, "pci-bridge");
    qdev_prop_set_bit(DEVICE(bridge), "shpc", false);
    qdev_prop_set_uint8(DEVICE(bridge), "chassis_nr", 1);
    pci_realize_and_unref(bridge, h->bus, &error_fatal);
    s->fs5_pcie_bridge = bridge;
    dev = pci_new(0, TYPE_FS5_BEAUNE);
    s->fs5_beaune = (Fs5BeauneState *)dev;
    s->fs5_beaune->boot_dir = g_strdup(s->fs5_beaune_boot_dir);
    pci_realize_and_unref(dev, pci_bridge_get_sec_bus(PCI_BRIDGE(bridge)),
                          &error_fatal);
}

static void fs5_pcie_init(A6KMachineState *s)
{
    MemoryRegion *sysmem = get_system_memory();
    if (s->fs5_beaune_enabled) {
        fs5_pcie_attach_beaune(s);
    }
    memory_region_init_io(&s->fs5_pcie_local_mr, OBJECT(s),
                          &fs5_pcie_local_ops, s, "fs5.pcie-local", 0x2000);
    memory_region_add_subregion_overlap(sysmem, 0xf0100000,
                                        &s->fs5_pcie_local_mr, 100);
    memory_region_init_io(&s->fs5_pcie_remap_mr, OBJECT(s),
                          &fs5_pcie_remap_ops, s, "fs5.pcie-remap", 0x1000);
    memory_region_add_subregion(sysmem, 0x3f000000, &s->fs5_pcie_remap_mr);
    /* The controller remaps bus/device/function through its selector. */
    memory_region_init_io(&s->fs5_pcie_config_mr, OBJECT(s),
                          &fs5_pcie_config_ops, s, "fs5.pcie-configuration",
                          0x1000000);
    memory_region_add_subregion(sysmem, 0x3c000000, &s->fs5_pcie_config_mr);
    qemu_register_reset(fs5_pcie_reset, s);
    info_report("sony-fs5: PCIe %s", s->fs5_beaune_enabled ?
                "Beaune transport enabled; external codec execution required" :
                "root-controller bring-up, no downstream device");
}
