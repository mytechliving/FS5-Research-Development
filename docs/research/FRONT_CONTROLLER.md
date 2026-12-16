# FS5 front controller

The FS5 profile supplies a generated slot-A response on SIO channel 3.
It models the normal power-switch position, a fixed good power supply, and
RTC. Other controller telemetry and commands remain unimplemented; no
captured reply is shipped.

## Verified interface

FS5 4.03 `av-cam` at VA `0x439b5044` sends a 128-byte transfer to OSAL
queue `0x00740017`. The live descriptor starts `03 00 05 0e`: SIO3,
with chip-select coordinates GPIO5.14. Backup properties `0x00f900d4`,
`0x00f900b1`, and `0x00f9006d` contain 3, 5, and 14 respectively.
The SIO3 register bank is `0xf2405600`; its FIFO starts at `0xf2405700`.

Packets have a 126-byte payload followed by a little-endian
CRC-16/CCITT-FALSE (initial value `0xffff`, polynomial `0x1021`).
The ordinary outgoing packet has type `0x21`; the incoming packet has
type `0x20`.

| RX bytes | Meaning and evidence |
| --- | --- |
| 0 | Packet type `0x20` |
| 4, 5 | Supply samples `0xc3`, `0x93` (`0x439b5b70`) |
| 6 | RTC status; exactly 2 means valid (`0x439b6a78`) |
| 7â€“12 | Binary year since 2000, month, day, hour, minute, second (`0x439b6a18`) |
| 28â€“29 | Key word (`0x439badc0`); bit 0 is the power switch |
| 95 | Supply presence bit 0; smart-battery protocol bit 2 remains clear (`0x439baae4`) |
| 126â€“127 | CRC, low byte first (`0x43badb58`) |

Backup property `0x01120000`, row offset `0x119c`, maps status word 0
bit 0 to physical key `0x01d2`, `SLIKEY_SLI_POWER_OFF`. This is the
only front-status input in that FS5 table. A power-on response supplies
bit 0 as 1; HOLD is independently read from the ADC input table.

The stock callback for status queue `0x00280132` is `0x439ba6f4`.
It copies the front key record through `0x43baefce`. In `libObj.so`,
physical key `0x01d2` maps to logical `0x15080080` at file offset
`0x1417ee8`. `ViewRootPowerSw` queries that state at ELF VA `0x92a848`;
its off predicate tests for state 2. The working generated-response
boot reads state 1.

## RTC writes

`av-cam` VA `0x439b6bec` writes the seven-byte clock request into TX
bytes 4â€“10: operation 2 followed by the six date bytes. Its completion
path at `0x439b9b98` checks RX status bit 1 and matching date bytes.

The model validates the packet CRC and calendar date, stores an offset
from QEMU's configured RTC, and echoes the requested date while the
request remains asserted. When the request clears, the clock continues
to advance. CPU reset clears a pending transaction but retains the RTC
offset. Invalid packets and unsupported commands return `0xff` bytes
instead of echoing the outgoing packet.

## Native evidence

`logs/front-link-trace-1795966025/result.json` records the original
failure: with no SIO3 peripheral, RX matched TX byte for byte. Three
captured type-`0x21` packets had valid CRCs, and the stock parser accepted
them as input and published zero key bits. That parser verifies the CRC
without rejecting the transmitted packet type.

The existing FS5 RAM capture independently contains a valid type-`0x20`
packet at PA `0x833981b8` and its type-`0x21` TX buffer at `0x83398238`.
A private replay experiment established the transport diagnosis and
produced Sony's CLOCK SET screen. That capture was from a USB workflow
and is not a normal-mode template.

The initial generated power-switch/RTC-only response rendered CLOCK SET
under debugger observation, but that result was timing-sensitive. A clean
production boot captured Sony's "Battery level low. Exchange battery."
warning and then powered the display off. Zero supply samples were not a
valid normal-power response.

`av-cam` VA `0x439b5b70` compares RX4 and RX5 with configuration bytes
`+0x0b` and `+0x20`. In the saved FS5 state, global PA `0x840aedfc` points
to VA `0x440334d8`; those thresholds are `0x51` and `0x5c`, and the
sample debounce count at `+0x08` is 12. The independent observed-good
samples are `0xc3` and `0x93`. `0x439baae4` consumes RX95 as supply
status; the generated model asserts only presence bit 0. It leaves
smart-battery protocol bit 2 clear, rather than copying the captured
smart-battery dialogue or USB state. These are raw sampled values;
conversion into volts is not established here.

`logs/front-generated-supply-1795967250/result.json` records the corrected
generated response in a clean boot with no debugger or serial input.
CLOCK SET remains visible at 45, 60, 75, and 90 seconds; an ordinary QMP
Select advances the stock setup focus. The NAND backing hash is unchanged
and the owned emulator exits at the end of the bounded probe.

This verifies real stock UI rendering and one normal control action.
Shooting video and color bars require their own validation.
