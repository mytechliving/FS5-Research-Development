/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * FS5's opt-in Beaune PCI transport. The stock beaune_drv.ko proves the
 * identity, BAR geometry, loader sizes and release register used below.
 * HCM is initially idle. An optional external native-firmware runner may
 * publish a result FIFO entry; no result content or encoded frame is made up.
 */
#include "hw/pci/pci.h"
#include "hw/pci/pci_device.h"
#include "hw/pci/pci_host.h"
#include "hw/pci/pci_bridge.h"
#include "hw/core/qdev-properties.h"
#include "qemu/bswap.h"
#include "qemu/timer.h"
#include <glib/gstdio.h>

#define TYPE_FS5_BEAUNE "fs5-beaune"
#define FS5_BEAUNE_IPL_OFFSET 0x1fc00000u
#define FS5_BEAUNE_DESC_OFFSET 0x1fc05fd0u
#define FS5_BEAUNE_IPL_SIZE 0x4e38u
#define FS5_BEAUNE_FIRMWARE_SIZE 0x15dfc4u

typedef struct Fs5BeauneState {
    PCIDevice parent_obj;
    MemoryRegion registers, auxiliary, ddr;
    uint32_t regs[0x6000 / 4];
    char *boot_dir;
    char *active_dir;
    uint32_t boot_generation;
    bool boot_published;
    QEMUTimer *peer_timer;
    uint32_t result_sequence;
    bool result_pending;
    bool peer_error;
    bool command_ready;
    uint32_t command_sequence;
    uint32_t command_ack_sequence;
    uint32_t command_fifo_slots;
    uint32_t command_doorbell_attempts;
    bool shared_ddr;
    bool platform_perst_asserted, platform_perst_armed;
    bool platform_perst_blocked, reload_after_perst;
} Fs5BeauneState;

typedef struct Fs5PcieHostState {
    PCIHostState parent_obj;
} Fs5PcieHostState;

static bool fs5_beaune_save(Fs5BeauneState *s, const char *name,
                            const void *data, size_t size)
{
    g_autofree char *path = g_build_filename(s->active_dir, name, NULL);
    g_autoptr(GError) err = NULL;
    if (!g_file_set_contents(path, data, size, &err)) {
        error_report("sony-fs5 Beaune: cannot save %s: %s", name, err->message);
        return false;
    }
    return true;
}

static void fs5_beaune_result_irq(Fs5BeauneState *s)
{
    /* Stock driver .text+468 checks condition and enable bit 2. */
    pci_set_irq(&s->parent_obj, s->result_pending &&
                (s->regs[0x40a4 / 4] & 4));
}

static void fs5_beaune_poll_peer(void *opaque)
{
    Fs5BeauneState *s = opaque;
    if (!s->boot_published || s->peer_error) {
        return;
    }
    g_autofree char *stopped = g_build_filename(s->active_dir, "native-peer-stopped.bin", NULL);
    if (g_file_test(stopped, G_FILE_TEST_EXISTS)) {
        s->command_ready = false;
        s->peer_error = true;
        return;
    }
    if (s->command_fifo_slots > 1) {
        while (s->command_ack_sequence < s->command_sequence) {
            g_autofree char *name = g_strdup_printf("native-command-%08u.ack",
                                                    s->command_ack_sequence + 1);
            g_autofree char *path = g_build_filename(s->active_dir, name, NULL);
            g_autofree char *data = NULL;
            gsize length = 0;
            GStatBuf info;
            if (!g_file_test(path, G_FILE_TEST_EXISTS)) {
                break;
            }
            if (g_stat(path, &info) || info.st_size != 1 ||
                !g_file_get_contents(path, &data, &length, NULL) ||
                length != 1 || data[0] != 1) {
                s->peer_error = true;
                error_report("sony-fs5 Beaune: invalid native command consumption");
                return;
            }
            s->command_ack_sequence++;
        }
    }
    if (!s->command_ready && s->command_sequence != UINT32_MAX) {
        g_autofree char *name = g_strdup_printf("native-command-%08u.ready",
                                                s->command_sequence + 1);
        g_autofree char *ready = g_build_filename(s->active_dir, name, NULL);
        /* Single-slot compatibility follows every native credit. FIFO mode
         * latches the first admission and frees slots only on native pops. */
        if (s->command_sequence == 0 && !g_file_test(ready, G_FILE_TEST_EXISTS)) {
            g_free(ready);
            ready = g_build_filename(s->active_dir, "native-command-ready.bin", NULL);
        }
        GStatBuf info;
        g_autofree char *data = NULL;
        gsize length = 0;
        if (g_file_test(ready, G_FILE_TEST_EXISTS)) {
            if (g_stat(ready, &info) || info.st_size != 1 ||
                !g_file_get_contents(ready, &data, &length, NULL) ||
                length != 1 || data[0] != 1) {
                s->peer_error = true;
                error_report("sony-fs5 Beaune: invalid native command readiness");
                return;
            }
            s->command_ready = true;
        }
    }
    if (!s->result_pending) {
        g_autofree char *name = g_strdup_printf("native-result-%08u.bin",
                                                s->result_sequence + 1);
        g_autofree char *path = g_build_filename(s->active_dir, name, NULL);
        g_autofree char *payload = NULL;
        gsize length = 0;
        if (g_file_test(path, G_FILE_TEST_EXISTS)) {
            GStatBuf info;
            if (g_stat(path, &info) || info.st_size != 64 ||
                !g_file_get_contents(path, &payload, &length, NULL) ||
                length != 64) {
                error_report("sony-fs5 Beaune: invalid native peer result %s", path);
                s->peer_error = true;
                return;
            }
            if (s->result_sequence == 0) {
                g_autofree char *config_path = g_build_filename(s->active_dir,
                    "native-result-enable.bin", NULL);
                if (g_file_test(config_path, G_FILE_TEST_EXISTS)) {
                    g_autofree char *config = NULL;
                    gsize config_length = 0;
                    if (g_stat(config_path, &info) || info.st_size != 4 ||
                        !g_file_get_contents(config_path, &config, &config_length, NULL) ||
                        config_length != 4) {
                        error_report("sony-fs5 Beaune: invalid native interrupt configuration");
                        s->peer_error = true;
                        return;
                    }
                    /* Native SPU initializes this shared register before
                     * sending the startup result. Preserve its actual bytes. */
                    s->regs[0x40a4 / 4] = ldl_le_p(config);
                    info_report("sony-fs5 Beaune: native peer programmed result enable=0x%x",
                                s->regs[0x40a4 / 4]);
                }
            }
            /* Preserve bytes, not host integer serialization. Native AV-CAM
             * reverses each word in its version handler (43A9D2C0). */
            for (unsigned i = 0; i < 16; i++) {
                s->regs[0x5200 / 4 + i] = ldl_le_p(payload + i * 4);
            }
            s->result_sequence++;
            s->result_pending = true;
            fs5_beaune_result_irq(s);
            info_report("sony-fs5 Beaune: native peer result %u published",
                        s->result_sequence);
        }
    }
    timer_mod(s->peer_timer, qemu_clock_get_ms(QEMU_CLOCK_REALTIME) + 10);
}

static void fs5_beaune_release(Fs5BeauneState *s)
{
    /* A release write is not a reset assertion. The physical idle-resume
     * trial uploaded the trace image but left MBP source code unchanged.
     * Preserve an existing peer unless a complete platform PERST sequence or
     * an explicit machine reset permits a new generation. A PCI bus reset
     * alone has not established physical internal-core restart semantics.
     */
    if (s->platform_perst_asserted || s->platform_perst_blocked) {
        error_report("sony-fs5 Beaune: release rejected during held or "
                     "incomplete platform PERST");
        return;
    }
    if (s->boot_published) {
        info_report("sony-fs5 Beaune: repeated reset release without device "
                    "reset; existing native peer retained");
        return;
    }
    if (s->shared_ddr && s->boot_generation != 0) {
        error_report("sony-fs5 Beaune: shared DDR requires a fresh machine; "
                     "native process ownership across reset is not implemented");
        return;
    }
    const uint8_t *ddr = memory_region_get_ram_ptr(&s->ddr);
    const uint8_t *desc = ddr + FS5_BEAUNE_DESC_OFFSET;
    uint64_t source = (uint64_t)(uint32_t)ldl_le_p(desc + 4) << 32 |
                      (uint32_t)ldl_le_p(desc);
    uint32_t offset = ldl_le_p(desc + 32);
    g_autofree uint8_t *firmware = NULL;
    g_autofree char *json = NULL;
    g_autofree char *temporary = NULL;
    g_autofree char *published = NULL;

    info_report("sony-fs5 Beaune: ARM released MIPS reset; firmware "
                "aperture=0x%" PRIx64 " offset=0x%x; peer not yet running",
                source, offset);
    /* A release after device reset starts a distinct transport generation.
     * Old peers may still be finishing; isolate their files from the new boot. */
    timer_del(s->peer_timer);
    s->boot_published = false;
    s->result_pending = false;
    s->result_sequence = 0;
    s->command_ready = false;
    s->command_sequence = 0;
    s->command_ack_sequence = 0;
    s->peer_error = false;
    memset(s->regs + 0x4000 / 4, 0, sizeof(s->regs) - 0x4000);
    fs5_beaune_result_irq(s);
    if (!s->boot_dir) {
        return;
    }
    /* These are v4.03 driver contracts, not the firmware's expanded size. */
    if (ldl_le_p(desc + 8) != 0x04000000 ||
        ldl_le_p(desc + 16) != 0x80000000 ||
        ldl_le_p(desc + 20) != 0 || ldl_le_p(desc + 24) != 0x20000000 ||
        source < A6K_DDR_BASE || source > A6K_DDR_BASE + A6K_DDR_SIZE ||
        offset > 0x04000000 - FS5_BEAUNE_FIRMWARE_SIZE ||
        source + offset + FS5_BEAUNE_FIRMWARE_SIZE >
            A6K_DDR_BASE + A6K_DDR_SIZE) {
        error_report("sony-fs5 Beaune: invalid stock v4.03 boot descriptor; "
                     "no boot snapshot published");
        return;
    }
    firmware = g_malloc(FS5_BEAUNE_FIRMWARE_SIZE);
    if (address_space_read(&address_space_memory, source + offset,
                            MEMTXATTRS_UNSPECIFIED, firmware,
                            FS5_BEAUNE_FIRMWARE_SIZE) != MEMTX_OK) {
        error_report("sony-fs5 Beaune: cannot read uploaded firmware");
        return;
    }
    if (s->boot_generation == UINT32_MAX) {
        error_report("sony-fs5 Beaune: boot generation exhausted");
        return;
    }
    g_clear_pointer(&s->active_dir, g_free);
    if (s->boot_generation == 0) {
        s->active_dir = g_strdup(s->boot_dir);
    } else {
        g_autofree char *name = g_strdup_printf("boot-%08u", s->boot_generation + 1);
        s->active_dir = g_build_filename(s->boot_dir, name, NULL);
        if (g_mkdir(s->active_dir, 0700)) {
            error_report("sony-fs5 Beaune: cannot create fresh boot directory: %s", strerror(errno));
            return;
        }
    }
    published = g_build_filename(s->active_dir, "boot.json", NULL);
    if (g_file_test(published, G_FILE_TEST_EXISTS)) {
        error_report("sony-fs5 Beaune: refusing to reuse a published boot directory");
        return;
    }
    s->boot_generation++;
    if (!fs5_beaune_save(s, "ipl.bin", ddr + FS5_BEAUNE_IPL_OFFSET,
                         FS5_BEAUNE_IPL_SIZE) ||
        !fs5_beaune_save(s, "firmware.bin", firmware,
                         FS5_BEAUNE_FIRMWARE_SIZE) ||
        !fs5_beaune_save(s, "descriptor.bin", desc, 0x24)) {
        return;
    }
    json = g_strdup_printf("{\"schema\":1,\"source\":\"stock-arm-reset-release\",\"generation\":%u,"
        "\"firmware_address\":%" PRIu64 ",\"firmware_offset\":%u,"
        "\"firmware_size\":%u,\"ipl_size\":%u,\"descriptor_size\":36,"
        "\"release_register\":8192,\"release_value\":0,"
        "\"platform_perst_sequence\":%s,\"shared_ddr\":%s,\"peer_running\":false}\n",
        s->boot_generation, source, offset,
        FS5_BEAUNE_FIRMWARE_SIZE, FS5_BEAUNE_IPL_SIZE,
        s->reload_after_perst ? "true" : "false",
        s->shared_ddr ? "true" : "false");
    if (!fs5_beaune_save(s, "boot.json.tmp", json, strlen(json))) {
        return;
    }
    temporary = g_build_filename(s->active_dir, "boot.json.tmp", NULL);
    if (rename(temporary, published)) {
        error_report("sony-fs5 Beaune: cannot publish boot.json: %s",
                     strerror(errno));
        return;
    }
    s->boot_published = true;
    timer_mod(s->peer_timer, qemu_clock_get_ms(QEMU_CLOCK_REALTIME) + 10);
    info_report("sony-fs5 Beaune: authentic ARM uploads captured in %s",
                s->active_dir);
}

static uint32_t fs5_beaune_free_commands(Fs5BeauneState *s)
{
    if (!s->command_ready || s->peer_error || s->command_sequence == UINT32_MAX) {
        return 0;
    }
    if (s->command_fifo_slots == 1) {
        return 1;
    }
    /* Three read-only physical FS5 standby samples report ten available
     * commands. Occupied slots remain immutable numbered packet files. */
    return s->command_fifo_slots - (s->command_sequence - s->command_ack_sequence);
}

static uint64_t fs5_beaune_read(void *opaque, hwaddr off, unsigned size)
{
    Fs5BeauneState *s = opaque;
    uint32_t value = off < sizeof(s->regs) ? s->regs[off / 4] : 0;
    /* Slot credits and result status belong to the external native peer,
     * never to guest-written flags. */
    switch (off & ~3) {
    case 0x4000:
        value = fs5_beaune_free_commands(s);
        break;
    case 0x4008: case 0x4030:
    case 0x4080:
        value = 0;
        break;
    case 0x4088:
        value = s->result_pending ? 1 : 0;
        break;
    case 0x40b0:
        value = s->result_pending ? 4 : 0;
        break;
    }
    return (value >> (8 * (off & 3))) & (UINT32_MAX >> (32 - 8 * size));
}

static void fs5_beaune_write(void *opaque, hwaddr off,
                             uint64_t value, unsigned size)
{
    Fs5BeauneState *s = opaque;
    uint32_t mask = (UINT32_MAX >> (32 - 8 * size)) << (8 * (off & 3));
    if (off < sizeof(s->regs)) {
        s->regs[off / 4] = (s->regs[off / 4] & ~mask) |
                           (((uint32_t)value << (8 * (off & 3))) & mask);
    }
    if (off == 0x2000 && size == 4 && value == 0) {
        fs5_beaune_release(s);
    }
    if (off == 0x408c && size == 4 && value == 1) {
        if (s->result_pending) {
            if (s->boot_dir) {
                g_autofree char *ack = g_strdup_printf("native-result-%08u.ack", s->result_sequence);
                const uint8_t consumed = 1;
                if (!fs5_beaune_save(s, ack, &consumed, 1)) {
                    s->peer_error = true;
                }
            }
            info_report("sony-fs5 Beaune: native peer result %u consumed by ARM",
                        s->result_sequence);
        }
        s->result_pending = false;
    }
    if (off == 0x4004 && size == 4 && value == 1) {
        uint32_t free_commands = fs5_beaune_free_commands(s);
        s->command_doorbell_attempts++;
        if (s->command_doorbell_attempts <= 16 ||
            !(s->command_doorbell_attempts & 0xff)) {
            info_report("sony-fs5 Beaune: ARM command doorbell %u; ready=%u; "
                        "free=%u; sequence=%u; acknowledged=%u; peer_error=%u",
                        s->command_doorbell_attempts,
                        (unsigned)s->command_ready,
                        free_commands, s->command_sequence,
                        s->command_ack_sequence, (unsigned)s->peer_error);
        }
    }
    if (off == 0x4004 && size == 4 && value == 1 && fs5_beaune_free_commands(s)) {
        uint8_t payload[64];
        for (unsigned i = 0; i < 16; i++) {
            stl_le_p(payload + i * 4, s->regs[0x5000 / 4 + i]);
        }
        if (s->command_fifo_slots == 1) {
            s->command_ready = false;
        }
        g_autofree char *name = g_strdup_printf("native-command-%08u.bin",
                                                s->command_sequence + 1);
        g_autofree char *temporary = g_strconcat(name, ".tmp", NULL);
        g_autofree char *source = g_build_filename(s->active_dir, temporary, NULL);
        g_autofree char *destination = g_build_filename(s->active_dir, name, NULL);
        if (g_file_test(destination, G_FILE_TEST_EXISTS) ||
            !fs5_beaune_save(s, temporary, payload, sizeof(payload)) ||
            g_rename(source, destination)) {
            s->peer_error = true;
            error_report("sony-fs5 Beaune: cannot publish fresh native command");
        } else {
            s->command_sequence++;
            info_report("sony-fs5 Beaune: ARM command %u captured for native peer",
                        s->command_sequence);
        }
    }
    if ((off & ~3) == 0x40a4 || off == 0x408c) {
        fs5_beaune_result_irq(s);
    }
}

static uint64_t fs5_beaune_aux_read(void *opaque, hwaddr off, unsigned size)
{
    return 0;
}

static void fs5_beaune_aux_write(void *opaque, hwaddr off,
                                 uint64_t value, unsigned size)
{
    /* Auxiliary hardware has not yet been recovered. */
}

static const MemoryRegionOps fs5_beaune_ops = {
    .read = fs5_beaune_read, .write = fs5_beaune_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};
static const MemoryRegionOps fs5_beaune_aux_ops = {
    .read = fs5_beaune_aux_read, .write = fs5_beaune_aux_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};

static void fs5_beaune_reset(DeviceState *dev)
{
    Fs5BeauneState *s = (Fs5BeauneState *)dev;
    PCIBus *bus = pci_get_bus(&s->parent_obj);
    bool bus_reset = bus->parent_dev &&
        (pci_get_word(bus->parent_dev->config + PCI_BRIDGE_CONTROL) &
         PCI_BRIDGE_CTL_BUS_RESET);
    bool retain_boot = bus_reset && s->boot_published;

    memset(s->regs, 0, sizeof(s->regs));
    s->result_pending = false;
    s->command_ready = false;
    s->command_sequence = 0;
    s->command_ack_sequence = 0;
    s->command_doorbell_attempts = 0;
    s->result_sequence = 0;
    s->boot_published = retain_boot;
    s->peer_error = retain_boot;
    if (!bus_reset) {
        s->platform_perst_asserted = false;
        s->platform_perst_armed = false;
        s->platform_perst_blocked = false;
    }
    s->reload_after_perst = false;
    if (s->peer_timer) {
        timer_del(s->peer_timer);
    }
    pci_set_irq(&s->parent_obj, 0);
    if (retain_boot) {
        /* The physical 2026-12-04 parent-bus reset restored PCI config but
         * did not expose the newly uploaded MBP image. Do not fabricate a
         * second core boot or assume FIFO survival. Stop this peer until an
         * explicit machine reset; preserve its evidence directory. */
        error_report("sony-fs5 Beaune: PCI bus reset core semantics "
                     "unverified; native peer stopped, no new boot");
    }
    /* Keep generation monotonic across device resets within this process. */
}

static void fs5_beaune_platform_perst(Fs5BeauneState *s, bool asserted,
                                      bool bridge_asserted)
{
    /* Original pcie_port_perst changes bridge3E bit6, then root408 bit0.
     * The physical trial installed the new source image only with this
     * platform sequence. Its later recording initialization stalled. Model
     * the reload boundary, never a successful codec initialization.
     */
    s->platform_perst_asserted = asserted;
    if (asserted) {
        s->platform_perst_armed = bridge_asserted;
        s->platform_perst_blocked = true;
        s->peer_error = true;
        s->result_pending = false;
        s->command_ready = false;
        s->command_sequence = 0;
        s->command_ack_sequence = 0;
        timer_del(s->peer_timer);
        memset(s->regs, 0, sizeof(s->regs));
        pci_set_irq(&s->parent_obj, 0);
    } else if (s->platform_perst_armed && !bridge_asserted) {
        s->platform_perst_armed = false;
        s->platform_perst_blocked = false;
        s->boot_published = false;
        s->peer_error = false;
        s->result_sequence = 0;
        s->reload_after_perst = true;
        info_report("sony-fs5 Beaune: platform PERST sequence completed; "
                    "next upload may start a new native generation");
    } else {
        s->platform_perst_armed = false;
        s->platform_perst_blocked = true;
        error_report("sony-fs5 Beaune: incomplete platform PERST sequence; "
                     "reload blocked");
    }
}

static void fs5_beaune_realize(PCIDevice *dev, Error **errp)
{
    ERRP_GUARD();
    Fs5BeauneState *s = (Fs5BeauneState *)dev;
    if (s->command_fifo_slots < 1 || s->command_fifo_slots > 256) {
        error_setg(errp, "FS5 Beaune command-fifo-slots must be between 1 and256");
        return;
    }
    memory_region_init_io(&s->registers, OBJECT(s), &fs5_beaune_ops, s,
                          "fs5.beaune-registers", 32 * MiB);
    memory_region_init_io(&s->auxiliary, OBJECT(s), &fs5_beaune_aux_ops, s,
                          "fs5.beaune-auxiliary", 32 * MiB);
    if (s->shared_ddr) {
        g_autofree char *path = NULL;
        if (!s->boot_dir) {
            error_setg(errp, "FS5 shared DDR requires a private boot directory");
            return;
        }
        path = g_build_filename(s->boot_dir, "shared-ddr.bin", NULL);
        if (g_file_test(path, G_FILE_TEST_EXISTS)) {
            error_setg(errp, "FS5 shared DDR requires a new backing file");
            return;
        }
        memory_region_init_ram_from_file(&s->ddr, OBJECT(s), "fs5.beaune-ddr",
                                        512 * MiB, 0, RAM_SHARED, path, 0, errp);
    } else {
        memory_region_init_ram(&s->ddr, OBJECT(s), "fs5.beaune-ddr", 512 * MiB,
                               errp);
    }
    if (*errp) {
        return;
    }
    pci_register_bar(dev, 0, PCI_BASE_ADDRESS_MEM_TYPE_64, &s->registers);
    pci_register_bar(dev, 2, PCI_BASE_ADDRESS_MEM_TYPE_64, &s->auxiliary);
    pci_register_bar(dev, 4, PCI_BASE_ADDRESS_MEM_TYPE_64, &s->ddr);
    dev->config[PCI_INTERRUPT_PIN] = 1;
    s->peer_timer = timer_new_ms(QEMU_CLOCK_REALTIME, fs5_beaune_poll_peer, s);
}

static void fs5_beaune_exit(PCIDevice *dev)
{
    Fs5BeauneState *s = (Fs5BeauneState *)dev;
    if (s->peer_timer) {
        timer_free(s->peer_timer);
        s->peer_timer = NULL;
    }
    g_clear_pointer(&s->active_dir, g_free);
}

static const Property fs5_beaune_properties[] = {
    DEFINE_PROP_UINT32("command-fifo-slots", Fs5BeauneState, command_fifo_slots, 1),
    DEFINE_PROP_BOOL("shared-ddr", Fs5BeauneState, shared_ddr, false),
};

static void fs5_beaune_class_init(ObjectClass *oc, const void *data)
{
    PCIDeviceClass *pc = PCI_DEVICE_CLASS(oc);
    DeviceClass *dc = DEVICE_CLASS(oc);
    pc->realize = fs5_beaune_realize;
    pc->exit = fs5_beaune_exit;
    pc->vendor_id = 0x104d;
    pc->device_id = 0x9093;
    /* The bound Sony driver matches vendor/device, not class. */
    pc->class_id = PCI_CLASS_OTHERS;
    dc->desc = "FS5 Beaune PCI transport (codec execution external)";
    device_class_set_props(dc, fs5_beaune_properties);
    device_class_set_legacy_reset(dc, fs5_beaune_reset);
}

static const TypeInfo fs5_beaune_types[] = {
    { .name = TYPE_FS5_BEAUNE, .parent = TYPE_PCI_DEVICE,
      .instance_size = sizeof(Fs5BeauneState),
      .class_init = fs5_beaune_class_init,
      .interfaces = (const InterfaceInfo[]) {
          { INTERFACE_CONVENTIONAL_PCI_DEVICE }, { }
      } },
    { .name = "fs5-pcie-host", .parent = TYPE_PCI_HOST_BRIDGE,
      .instance_size = sizeof(Fs5PcieHostState) },
};
DEFINE_TYPES(fs5_beaune_types)
