/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * PXW-FS5 direct-kernel profile of the CXD90014 board.
 * Included by sony_a6000.c after its common board implementation.
 *
 * Verified against the locally extracted FS5 4.03 kernel/settings:
 *   Image 0x80038000, initrd 0x80628000, kemco 0x80033000,
 *   machine ID 0xda8, DDR 1 GiB at 0x80000000.
 * This is bring-up support, not a model of the complete FS5 camera.
 * In particular, no A6000 sub-micro replay, key map, NAND boot tables,
 * saved calibration, or warm-resume policy is used for this profile.
 */

#include "hw/block/cxd90014_fs5_params.h"
#include "sony_fs5_pcie.inc"
#include "sony_fs5_input.inc"
#include "sony_fs5_front.inc"
#include "sony_fs5_sensor.inc"
#include "sony_fs5_rc_stream.inc"
#include "sony_fs5_src_stream.inc"

enum {
    FS5_CALIBRATION_REQUEST = 1u << 0,
    FS5_CALIBRATION_APPLY = 1u << 1,
};

/* v4.03 starts calibration, writes its coefficients, then applies them.
 * The simulated receiver completes these two phases without a sensor link.
 */
static uint64_t fs5_calibration_read(void *opaque, hwaddr offset, unsigned size)
{
    A6KMachineState *s = opaque;

    return offset == 0 ? s->fs5_calibration_control : s->fs5_calibration_status;
}

static void fs5_calibration_write(void *opaque, hwaddr offset, uint64_t value,
                                  unsigned size)
{
    A6KMachineState *s = opaque;
    uint32_t phases = FS5_CALIBRATION_REQUEST | FS5_CALIBRATION_APPLY;
    uint32_t status = 0;

    if (offset != 0) {
        return;
    }
    if (value & FS5_CALIBRATION_REQUEST) {
        status |= FS5_CALIBRATION_REQUEST;
    }
    if ((value & phases) == phases &&
        (s->fs5_calibration_status & FS5_CALIBRATION_REQUEST)) {
        status |= FS5_CALIBRATION_APPLY;
    }
    s->fs5_calibration_control = value;
    s->fs5_calibration_status = status;
}

static const MemoryRegionOps fs5_calibration_ops = {
    .read = fs5_calibration_read,
    .write = fs5_calibration_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void fs5_nand_boot_data(A6KMachineState *s)
{
    /* FS5 saved-RAM lld .bss at VA 0x3f022800 (PA 0xbedd5800).
     * Geometry is 2048 blocks x 64 pages x 4096 bytes, like this HLE
     * backend. Timing word 7 and final word 12 differ from the A6000.
     * IRAM init_param and bad-block tables are deliberately not copied
     * from the A6000; an FS5-derived preload can supply those separately.
     */
    static const uint32_t info[13] = {
        0, 0xc0000c00, 6, 1, 0x800, 0x2e, 5, 0xea60,
        0, 0, 0, 0, 8,
    };
    uint32_t le[13];
    uint32_t ready = cpu_to_le32(2);

    for (size_t i = 0; i < ARRAY_SIZE(info); i++) {
        le[i] = cpu_to_le32(info[i]);
    }
    rom_add_blob_fixed("fs5.nand-devinfo", le, sizeof(le), 0x3f00);
    rom_add_blob_fixed("fs5.arm7-status", &ready, sizeof(ready), 0x3f40);
    if (s->fs5_nand_bootstrap) {
        /* Explicit synthetic chip policy: no factory bad blocks. FS5
         * nand.ko boot_mode=1 scans this uint16_t list until 0xffff (or
         * 0x300 entries), then appends the six reserved boot blocks
         * itself. This is not a recovered per-camera bad-block map.
         * Controller words below are from the
         * verified stock FS5 nand.ko runtime init_reg_param; the pointer
         * in init_param is relocated to this emulated IRAM allocation.
         */
        uint16_t factory_bad[0x300];
        static const uint32_t param[5] = {
            0, 0xc0000c00, 6, 8, 0xc0001514,
        };
        uint32_t param_le[55];

        for (size_t i = 0; i < ARRAY_SIZE(factory_bad); i++) {
            factory_bad[i] = cpu_to_le16(0xffff);
        }
        for (size_t i = 0; i < ARRAY_SIZE(param); i++) {
            param_le[i] = cpu_to_le32(param[i]);
        }
        for (size_t i = 0; i < ARRAY_SIZE(fs5_nand_init_regs); i++) {
            param_le[5 + i] = cpu_to_le32(fs5_nand_init_regs[i]);
        }
        rom_add_blob_fixed("fs5.nand-synthetic-ibt", factory_bad,
                           sizeof(factory_bad), 0xc0000c00);
        rom_add_blob_fixed("fs5.nand-initparam", param_le,
                           sizeof(param_le), 0xc0001500);
    }
    info_report("sony-fs5: experimental NAND HLE with FS5 devinfo; "
                "synthetic boot-block table %s",
                s->fs5_nand_bootstrap ? "enabled" : "disabled");
}

static void fs5_boot_reset(void *opaque)
{
    A6KMachineState *s = opaque;
    AddressSpace *as = &address_space_memory;
    uint32_t mbox[3] = { 0 };
    uint32_t entry = cpu_to_le32(A6K_KERNEL_ADDR);

    fs5_ir_reset(s->fs5_sircs);
    s->fs5_ladder_pressed = 0;
    s->fs5_calibration_control = 0;
    s->fs5_calibration_status = 0;
    if (s->fs5_sensor) {
        fs5_sensor_reset(s->fs5_sensor);
    }
    address_space_write(as, A6K_SMP_MBOX, MEMTXATTRS_UNSPECIFIED,
                        mbox, sizeof(mbox));
    address_space_write(as, A6K_STUB_ENTRY_LIT, MEMTXATTRS_UNSPECIFIED,
                        &entry, sizeof(entry));
    address_space_write(as, A6K_KERNEL_ADDR, MEMTXATTRS_UNSPECIFIED,
                        s->kernel, s->kernel_len);
    /* The Sony command line reserves and scans an 8 MiB initrd window. */
    address_space_set(as, A6K_INITRD_ADDR, 0, 8 * MiB,
                      MEMTXATTRS_UNSPECIFIED);
    if (s->initrd_len) {
        address_space_write(as, A6K_INITRD_ADDR, MEMTXATTRS_UNSPECIFIED,
                            s->initrd, s->initrd_len);
    }
    a6k_write_kemco(s->cmdline);
    info_report("sony-fs5: direct boot Image %zu bytes at 0x80038000, "
                "initrd %zu bytes at 0x80628000; FS5 kemco supplied by host",
                s->kernel_len, s->initrd_len);
}

static void fs5_init(MachineState *ms)
{
    A6KMachineState *s = A6K_MACHINE(ms);

    if (!ms->kernel_cmdline || !*ms->kernel_cmdline) {
        error_report("sony-fs5: -append with the FS5 kemco command line "
                     "is required; the A6000 defaults are incompatible");
        exit(1);
    }
    if (s->submicro || s->submicro_file || s->still_capture ||
        s->still_source || s->loader ||
        s->rtc_lost || s->warm_resume || !s->wifi_off || s->nfc ||
        s->usb_socket || s->poff || (s->lens && strcmp(s->lens, "none"))) {
        error_report("sony-fs5: A6000 submicro, synthetic capture, loader, "
                     "RTC/warm resume, Wi-Fi, NFC, USB cable, "
                     "power policy and lens simulation are not FS5 models");
        exit(1);
    }
    if (s->nand_file && !s->nand_snapshot && !s->provision &&
        !s->fs5_nand_persist) {
        error_report("sony-fs5: writable NAND boot requires nand-persist=on");
        exit(1);
    }
    if (s->fs5_nand_persist && (!s->nand_file || s->nand_snapshot ||
        s->provision || !s->fs5_nand_bootstrap ||
        !g_file_test(s->nand_file, G_FILE_TEST_IS_REGULAR) ||
        get_image_size(s->nand_file, &error_fatal) != 513 * MiB + 16 * KiB)) {
        error_report("sony-fs5: nand-persist requires an existing provisioned "
                     "NAND with nand-snapshot=off,nand-bootstrap=on");
        exit(1);
    }
    if (s->fs5_nand_bootstrap && !s->nand_file) {
        error_report("sony-fs5: nand-bootstrap=on requires nand=FILE");
        exit(1);
    }
    if (s->provision) {
        if (!s->nand_file || s->nand_snapshot || !s->fs5_nand_bootstrap) {
            error_report("sony-fs5: provision requires nand=NEW_FILE, "
                         "nand-snapshot=off,nand-bootstrap=on");
            exit(1);
        }
        if (g_file_test(s->nand_file, G_FILE_TEST_EXISTS) ||
            g_file_test(s->nand_file, G_FILE_TEST_IS_SYMLINK)) {
            error_report("sony-fs5: provision NAND output already exists: %s",
                         s->nand_file);
            exit(1);
        }
        if (get_image_size(s->provision, &error_fatal) != 483 * MiB) {
            error_report("sony-fs5: provision image must be exactly 483 MiB");
            exit(1);
        }
    }
    if (s->fs5_beaune_enabled && s->provision) {
        error_report("sony-fs5: Beaune BAR0 conflicts with provision ROM");
        exit(1);
    }
    if (s->fs5_beaune_boot_dir && (!s->fs5_beaune_enabled ||
        !g_file_test(s->fs5_beaune_boot_dir, G_FILE_TEST_IS_DIR))) {
        error_report("sony-fs5: beaune-boot-dir requires beaune=on and an existing directory");
        exit(1);
    }
    if (s->fs5_sensor_input) {
        s->fs5_sensor = g_new0(Fs5SensorPipeline, 1);
        s->fs5_sensor->vfx_preview = !s->fs5_vfx_iib;
        if (!fs5_sensor_source_load(&s->fs5_sensor->source, s->fs5_sensor_input,
                                    &error_fatal)) {
            exit(1);
        }
        s->fs5_virtual_imager = true;
        info_report("sony-fs5: virtual sensor input enabled");
    }
    cxd90014_fs5_iib_create(OBJECT(ms));
    a6k_init(ms);
    fs5_rc_stream_init(s);
    fs5_src_stream_init(s);
    fs5_pcie_init(s);
    if (s->fs5_virtual_imager) {
        memory_region_init_io(&s->fs5_calibration_mmio, OBJECT(s),
                              &fs5_calibration_ops, s, "fs5-calibration", 8);
        memory_region_add_subregion(get_system_memory(), 0xfc0f0044,
                                    &s->fs5_calibration_mmio);
        info_report("sony-fs5: virtual sensor receiver calibration enabled");
    }
    /* Backup key 0x70f9 detects the removable LCD on ADC0 channel 5.
     * The attached FS5 panel sampled 330 (connected band 261..392). */
    cxd90014_adc_set_idle(s->adc[0], 5, 330);
    /* Backup key 0x70e6 is the handle zoom rocker on ADC1 channel 5.
     * Its neutral band is 0x18f..0x270. A rail-high sample commands zoom. */
    cxd90014_adc_set_idle(s->adc[1], 5, 512);
    /* Backup key 0x70c8 reads the HOLD switch on ADC1 channel 8.
     * The unlocked FS5 sampled 107, in the unlocked band 56..159. */
    cxd90014_adc_set_idle(s->adc[1], 8, 107);
    /* The FS5 ring-dial update calls av-cam 0x43717d28, which writes
     * bit 0 and waits for the counter snapshot request to clear. */
    a6k_regfile_ex("fs5.ring-latch", 0xf3c081e0, 4, NULL, "0=1", 0);
    if (s->kernel_len > A6K_INITRD_ADDR - A6K_KERNEL_ADDR) {
        error_report("sony-fs5: raw Image overlaps the initrd load window");
        exit(1);
    }
}

static void fs5_instance_init(Object *obj)
{
    A6KMachineState *s = A6K_MACHINE(obj);
    s->fs5_profile = true;
    s->warm_resume = false;
    s->wifi_off = true;
    s->nand_snapshot = true;
}

static bool fs5_get_nand_bootstrap(Object *obj, Error **errp)
{
    return A6K_MACHINE(obj)->fs5_nand_bootstrap;
}

static void fs5_set_nand_bootstrap(Object *obj, bool value, Error **errp)
{
    A6K_MACHINE(obj)->fs5_nand_bootstrap = value;
}

static bool fs5_get_nand_persist(Object *obj, Error **errp)
{
    return A6K_MACHINE(obj)->fs5_nand_persist;
}

static void fs5_set_nand_persist(Object *obj, bool value, Error **errp)
{
    A6K_MACHINE(obj)->fs5_nand_persist = value;
}

static bool fs5_get_beaune(Object *obj, Error **errp)
{
    return A6K_MACHINE(obj)->fs5_beaune_enabled;
}

static bool fs5_get_virtual_imager(Object *obj, Error **errp)
{
    return A6K_MACHINE(obj)->fs5_virtual_imager;
}

static char *fs5_get_sensor_input(Object *obj, Error **errp)
{
    return g_strdup(A6K_MACHINE(obj)->fs5_sensor_input);
}

static void fs5_set_sensor_input(Object *obj, const char *value, Error **errp)
{
    A6KMachineState *s = A6K_MACHINE(obj);

    g_free(s->fs5_sensor_input);
    s->fs5_sensor_input = g_strdup(value);
}

static void fs5_set_virtual_imager(Object *obj, bool value, Error **errp)
{
    A6K_MACHINE(obj)->fs5_virtual_imager = value;
}

static bool fs5_get_spica_control(Object *obj, Error **errp)
{
    return A6K_MACHINE(obj)->fs5_spica_control;
}

static void fs5_set_spica_control(Object *obj, bool value, Error **errp)
{
    A6K_MACHINE(obj)->fs5_spica_control = value;
}

static bool fs5_get_vfx_iib(Object *obj, Error **errp)
{
    return A6K_MACHINE(obj)->fs5_vfx_iib;
}

static void fs5_set_vfx_iib(Object *obj, bool value, Error **errp)
{
    A6K_MACHINE(obj)->fs5_vfx_iib = value;
}

static void fs5_set_beaune(Object *obj, bool value, Error **errp)
{
    A6K_MACHINE(obj)->fs5_beaune_enabled = value;
}

static char *fs5_get_beaune_dir(Object *obj, Error **errp)
{
    return g_strdup(A6K_MACHINE(obj)->fs5_beaune_boot_dir);
}

static void fs5_set_beaune_dir(Object *obj, const char *value, Error **errp)
{
    A6KMachineState *s = A6K_MACHINE(obj);
    g_free(s->fs5_beaune_boot_dir);
    s->fs5_beaune_boot_dir = g_strdup(value);
}

static GlobalProperty fs5_vph_defaults[] = {
    { "cxd90014-vph", "log-idle-scanout", "off" },
};

static void fs5_class_init(ObjectClass *oc, const void *data)
{
    MachineClass *mc = MACHINE_CLASS(oc);
    object_class_property_add_bool(oc, "virtual-imager",
                                  fs5_get_virtual_imager, fs5_set_virtual_imager);
    object_class_property_set_description(oc, "virtual-imager",
        "Simulate the FS5 sensor receiver calibration phases");
    object_class_property_add_bool(oc, "spica-control",
                                  fs5_get_spica_control, fs5_set_spica_control);
    object_class_property_set_description(oc, "spica-control",
        "Experimental Spica command completion timers; no pixel processing");
    object_class_property_add_bool(oc, "vfx-iib", fs5_get_vfx_iib, fs5_set_vfx_iib);
    object_class_property_set_description(oc, "vfx-iib",
        "Experimental opaque UHD IIB transfer with backpressure and native VFX IRQs");
    object_class_property_add_str(oc, "sensor-input", fs5_get_sensor_input,
                                  fs5_set_sensor_input);
    object_class_property_set_description(oc, "sensor-input",
        "Feed the virtual FS5 sensor, chart or file:PATH (P6 PPM)");
    object_class_property_add_bool(oc, "beaune", fs5_get_beaune, fs5_set_beaune);
    object_class_property_add_str(oc, "beaune-boot-dir", fs5_get_beaune_dir,
                                  fs5_set_beaune_dir);
    object_class_property_set_description(oc, "beaune",
        "Experimental Beaune PCI transport; no synthesized codec responses");
    compat_props_add(mc->compat_props, fs5_vph_defaults,
                     G_N_ELEMENTS(fs5_vph_defaults));
    object_class_property_add_bool(oc, "nand-bootstrap",
                                  fs5_get_nand_bootstrap,
                                  fs5_set_nand_bootstrap);
    object_class_property_set_description(oc, "nand-bootstrap",
        "Experimental NAND probe: FS5 controller parameters with a "
        "synthetic chip bad-block list reserving only blocks 0 through 5");
    object_class_property_add_bool(oc, "nand-persist", fs5_get_nand_persist,
                                  fs5_set_nand_persist);
    object_class_property_set_description(oc, "nand-persist",
        "Enable guest writes to an existing provisioned session NAND");
    mc->desc = "Sony PXW-FS5 (CXD90014, experimental direct kernel boot)";
    mc->init = fs5_init;
    mc->default_ram_id = "fs5.ddr";
    /* The FS5 kernel's timer table proves the four clockevent routes. */
    mc->default_cpus = 4;
    mc->max_cpus = 4;
}

static const TypeInfo fs5_info = {
    .name = MACHINE_TYPE_NAME("sony-fs5"),
    .parent = TYPE_A6K_MACHINE,
    .instance_init = fs5_instance_init,
    .class_init = fs5_class_init,
};

static void fs5_register(void)
{
    type_register_static(&fs5_info);
}
type_init(fs5_register)
