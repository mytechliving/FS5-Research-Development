/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * FS5 front-controller slot A on SIO3 (chip select GPIO5.14).
 *
 * FS5 4.03 av-cam 439b5044 submits the 128-byte transfer. Its receiver
 * 439b9af8 verifies CRC-16/CCITT-FALSE, and 439badc0 reads the power key
 * from bytes 28..29. Backup 01120000 contains one front-key input:
 * word 0, bit 0, SLIKEY_SLI_POWER_OFF. One represents the ON position.
 *
 * 439b6a18/439b6a78 decode bytes 6..12 as status, year since 2000,
 * month, day, hour, minute, second; status 2 means valid. 439b6bec puts
 * clock writes in TX bytes 4..10. 439b9b98 waits for status bit 1 and
 * the six echoed date bytes before clearing that request.
 *
 * 439b5b70 compares supply samples RX4/RX5 with configured thresholds.
 * Use the independently observed good samples, with presence bit 0 in
 * RX95 (439baae4). Leave the smart-battery protocol bit 2 unset.
 * No captured packets, USB state, or memory-read replies are used.
 */
#include "migration/vmstate.h"

#define TYPE_FS5_FRONT "sony-fs5-front"
OBJECT_DECLARE_SIMPLE_TYPE(Fs5FrontState, FS5_FRONT)

struct Fs5FrontState {
    DeviceState parent_obj;
    bool sd_present;
    int64_t rtc_offset;
    bool set_pending;
    uint8_t set_date[6];
};

static uint16_t fs5_front_crc(const uint8_t *frame)
{
    uint16_t crc = 0xffff;

    for (int i = 0; i < 126; i++) {
        crc ^= frame[i] << 8;
        for (int bit = 0; bit < 8; bit++) {
            crc = (crc & 0x8000) ? (crc << 1) ^ 0x1021 : crc << 1;
        }
    }
    return crc;
}

static bool fs5_front_valid_date(const uint8_t *date)
{
    static const uint8_t month_days[] = {
        31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31,
    };
    unsigned days;

    if (date[0] > 99 || date[1] < 1 || date[1] > 12 ||
        date[3] > 23 || date[4] > 59 || date[5] > 59) {
        return false;
    }
    days = month_days[date[1] - 1];
    if (date[1] == 2 && date[0] % 4 == 0) {
        days++;                       /* years 2000..2099 */
    }
    return date[2] >= 1 && date[2] <= days;
}

static void fs5_front_xfer(void *opaque, int channel, uint8_t *buf, int len)
{
    Fs5FrontState *s = opaque;
    uint8_t tx[128];
    struct tm now;
    uint16_t crc;

    if (len != sizeof(tx) || channel != 3) {
        memset(buf, 0xff, len);
        return;
    }
    memcpy(tx, buf, sizeof(tx));
    /* An unhandled command must not receive its own valid TX packet. */
    memset(buf, 0xff, len);
    if (tx[0] != 0x21 ||
        fs5_front_crc(tx) != (uint16_t)(tx[126] | tx[127] << 8)) {
        return;
    }

    if (tx[4] == 2 && fs5_front_valid_date(tx + 5)) {
        if (!s->set_pending || memcmp(s->set_date, tx + 5, 6)) {
            struct tm want = {
                .tm_year = tx[5] + 100, .tm_mon = tx[6] - 1,
                .tm_mday = tx[7], .tm_hour = tx[8],
                .tm_min = tx[9], .tm_sec = tx[10],
            };
            qemu_get_timedate(&now, 0);
            s->rtc_offset = mktimegm(&want) - mktimegm(&now);
            memcpy(s->set_date, tx + 5, 6);
            s->set_pending = true;
        }
    } else {
        s->set_pending = false;
    }

    memset(buf, 0, len);
    buf[0] = 0x20;
    /* FS5 removable-media slot A: RX2 bit4 is port_state; bit0 is
     * hold acknowledgement for TX2 bit0. 439baff8 decodes the pair,
     * 439bb110 builds slot A state, and 439bb3cc/439baf74 sends it to
     * mcmn_drv's 0028017c queue. libInfraMediaDetect::Update checks
     * port_state before querying the actual SD controller. Report
     * presence only for the card attached to the board's slot A.
     * This models a card inserted at power-on; hotplug is not wired. */
    buf[2] = s->sd_present ? 0x10 | (tx[2] & 1) : 0;
    /* Observed FS5 samples exceed config thresholds 0x51 and 0x5c. */
    buf[4] = 0xc3;
    buf[5] = 0x93;
    buf[95] = 1;                     /* supply present, no smart-battery link */
    buf[28] = 1;                     /* fixed normal power-switch position */
    if (s->set_pending) {
        buf[6] = 2;
        memcpy(buf + 7, s->set_date, 6);
    } else {
        qemu_get_timedate(&now, s->rtc_offset);
        if (now.tm_year >= 100 && now.tm_year <= 199) {
            buf[6] = 2;
            buf[7] = now.tm_year - 100;
            buf[8] = now.tm_mon + 1;
            buf[9] = now.tm_mday;
            buf[10] = now.tm_hour;
            buf[11] = now.tm_min;
            buf[12] = now.tm_sec;
        }
    }
    crc = fs5_front_crc(buf);
    buf[126] = crc;
    buf[127] = crc >> 8;
}

static void fs5_front_reset(DeviceState *dev)
{
    Fs5FrontState *s = FS5_FRONT(dev);

    /* A CPU reset clears the transaction, not the battery-backed clock. */
    s->set_pending = false;
    memset(s->set_date, 0, sizeof(s->set_date));
}

static const VMStateDescription vmstate_fs5_front = {
    .name = TYPE_FS5_FRONT,
    .version_id = 1,
    .minimum_version_id = 1,
    .fields = (const VMStateField[]) {
        VMSTATE_INT64(rtc_offset, Fs5FrontState),
        VMSTATE_BOOL(set_pending, Fs5FrontState),
        VMSTATE_UINT8_ARRAY(set_date, Fs5FrontState, 6),
        VMSTATE_END_OF_LIST()
    },
};

static void fs5_front_class_init(ObjectClass *klass, const void *data)
{
    DeviceClass *dc = DEVICE_CLASS(klass);

    dc->user_creatable = false;
    dc->vmsd = &vmstate_fs5_front;
    device_class_set_legacy_reset(dc, fs5_front_reset);
}

static const TypeInfo fs5_front_type = {
    .name = TYPE_FS5_FRONT,
    .parent = TYPE_DEVICE,
    .instance_size = sizeof(Fs5FrontState),
    .class_init = fs5_front_class_init,
};

static void fs5_front_register(void)
{
    type_register_static(&fs5_front_type);
}
type_init(fs5_front_register)

static void fs5_front_init(A6KMachineState *s, DeviceState *sio)
{
    DeviceState *front = qdev_new(TYPE_FS5_FRONT);

    FS5_FRONT(front)->sd_present = drive_get(IF_SD, 0, 0) != NULL;
    object_property_add_child(OBJECT(s), "front-micro", OBJECT(front));
    qdev_realize_and_unref(front, NULL, &error_fatal);
    cxd90014_sio_attach(sio, 3, fs5_front_xfer, FS5_FRONT(front));
}
