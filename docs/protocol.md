# USB protocol

The stick enumerates as a vendor-specific USB 1.1 full-speed device. A microcontroller on the
module bridges USB to the register interface of the RAONTECH receiver. The host reads and writes
chip registers one at a time and pulls FIC and MSC data out of the chip's memory ports.

## Endpoints

| Endpoint | Type | Max packet | Use |
|---|---|---|---|
| `0x02` OUT | bulk | 64 | commands |
| `0x82` IN | bulk | 64 | ACKs, register values, FIC/MSC data |
| `0x81` IN | bulk | 8 | not used by the host software (nothing observed) |

## Command format

```
[cmd] 00 [len_lo] [len_hi] [reg] [data...]
```

The bridge answers every command on `0x82` with `cmd | 0x80` as the first byte.

| Operation | Host → `0x02` | Stick → `0x82` |
|---|---|---|
| Write register | `21 00 00 02 <reg> <val>` | `A1` |
| Select register page | write register `0x03` = page | `A1` |
| Read 1 register | `22 00 01 00 <reg>` | `A2 00 01 00 <val>` |
| Read FIC (page `0x0A`) | `22 00 80 01 10` (384 bytes) | `A2 00 80 01` + 384 bytes (12 FIBs × 32 B, CRC included) |
| Read MSC (page `0x0C`) | `22 00 00 08 10` (2048 bytes) | `A2 00 00 08` + data |

For reads, bytes 2–3 are the 16-bit little-endian transfer length and byte 4 is the register or
memory port (`0x10` for the FIC/MSC memory). Responses longer than 64 bytes arrive as several
packets.

### Difference from the omri-usb code

The original IRT code (`raontunerinput.cpp`) never reads the write ACK. With the bridge firmware on
this stick every write queues a one-byte `A1` on `0x82`. If a host does not consume these, register
reads return stale `A1` bytes instead of the `A2 ...` answer. `dab_raon.py` reads the ACK after
every write.

## Bridge (MCU) commands

`rtvRfSpecial()` in omri-usb sends three 4-byte commands that are handled by the bridge itself,
not by the receiver chip:

| Host → `0x02` | Stick → `0x82` | Interpretation |
|---|---|---|
| `10 00 00 01` | `90 00 00 00` | ACK |
| `00 00 00 00` | `80 44 41 42` | signature, ASCII `"DAB"` |
| `01 00 00 00` | `81 00 00 04` | probably the firmware version (4) |

## Register pages

| Page | Value |
|---|---|
| COMM | `0x04` |
| FM / T-DMB OFDM | `0x06` |
| HOST | `0x07` |
| DD (FEC for DAB) | `0x09` |
| FIC | `0x0A` |
| MSC0 | `0x0B` |
| MSC1 | `0x0C` |
| RF | `0x0F` |

## Useful registers

| Page | Register | Meaning |
|---|---|---|
| HOST | `0x7D` | power-up check: write `0x06`, read back `0x06` |
| RF | `0x15` | bit 0: ADC clock synthesizer lock, bit 1: RF PLL lock |
| RF | `0x23`–`0x26` | RF PLL N/F value for the channel |
| DD | `0x33` | interrupt status: bit 0 FIC, bit 4 MSC1, bit 5/6 MSC1 under/overrun, bit 7 OFDM lock |
| DD | `0x35` | interrupt clear: bit 0 FIC, bit 2 MSC1 |
| DD | `0x37` | bit 0: OFDM lock |
| DD | `0xFB` | bits 0–1 = `11`: FEC lock |
| DD | `0x3A` | open sub-channel: `0x80 | SubChId` |

The full initialisation sequence (power type, ADC clock, OFDM, FEC, RF tables) is in
`dab_raon.py`, ported line by line from `raontunerinput.cpp`.

## Audio

The chip does not decode audio. It returns the raw MSC sub-channel (DAB MP2 frames or DAB+
superframes), and the host has to do Reed-Solomon correction, superframe parsing and AAC decoding.
`dab_raon.py` does not implement audio playback yet.
