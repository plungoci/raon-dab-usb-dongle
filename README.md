# raon-dab-usb-dongle

Reverse-engineering notes and a user-space Python driver for the cheap **"DAB+ USB tuner for
Android head units"** sticks that enumerate as **`16C0:05DC` "DAB USB Dongle"**
(manufacturer string `wshtyr@126.com`). They are sold as *Universal DAB+ Tuner USBDAB01*, XTRONS
USBDAB01 and similar.

There is no Windows driver for these sticks and they are **not RTL-SDR dongles**. Inside is a USB
bridge MCU and a relabelled **RAONTECH** DAB/T-DMB receiver chip. The protocol is now known, and
`dab_raon.py` can initialise and tune the stick from a PC.

## Status

| Item | Status |
|---|---|
| Chip and USB protocol identified | ✅ |
| Power-up and full chip initialisation from Windows | ✅ tested |
| Tuning Band III 5A–13F (RF PLL lock) | ✅ tested |
| OFDM/FEC lock, FIC parsing (ensemble and service list) | ⚠️ implemented, tested only against synthetic data (no DAB on air at the author's location) |
| MSC read and audio (DAB MP2 / DAB+ AAC) | ❌ not yet |

Reports from people with DAB coverage are very welcome. Please open an issue with the output of
`python dab_raon.py scan`.

## Quick start (Windows)

1. Plug in the stick. Device Manager shows **DAB USB Dongle** with error code 28.
2. Run [Zadig](https://zadig.akeo.ie/), select **DAB USB Dongle** (`16C0 05DC`) and install **WinUSB**.
3. Install the dependencies:
   ```
   pip install -r requirements.txt
   ```
4. Run the driver:
   ```
   python tools/probe.py            # raw protocol check, should print A2 00 01 00 06
   python dab_raon.py init          # full initialisation
   python dab_raon.py scan          # scan Band III (add --lock-timeout 1 for a faster pass)
   python dab_raon.py tune 12C      # tune one channel and list the services
   ```
   Add `-v` for a register-level USB log.

On Linux, `pip install pyusb` is enough. Run as root or add a udev rule for `16c0:05dc`.

## Findings in short

- **Identification:** the Android app *DAB+ Radio USB* (`de.draisberghof.dabusb`) uses the IRT
  OMRI-USB library (`libirtdab.so`). Its open-source version,
  [hradio/omri-usb](https://github.com/hradio/omri-usb), maps `0x16C0, 0x05DC` to
  `RaonTunerInput` ("Raon DAB USB sticks").
- **Protocol:** register read/write commands over bulk endpoints `0x02`/`0x82`. Every write is
  ACKed with `0xA1`, a quirk the original code does not handle. See [docs/protocol.md](docs/protocol.md).
- **Hardware:** a USB bridge MCU (SSOP-28, marking removed, 24 MHz) and a QFN-40 receiver relabelled
  "Super Radio" (24.576 MHz). See [docs/hardware.md](docs/hardware.md).
- **No I/Q output:** the chip demodulates internally, so the stick cannot be used with SDR++ or SDR
  Console.
- **Audio decoding is the host's job:** the chip returns raw MSC sub-channel data.

## Repository layout

```
dab_raon.py              driver: init, tune, lock status, FIC reader and parser, CLI
tools/probe.py           raw protocol probe (shows ACKs and register answers)
docs/protocol.md         USB command format, register pages, bridge commands
docs/hardware.md         PCB, chips, USB identity, test results
docs/usb-descriptors.txt full UsbTreeView descriptor dump
docs/images/             PCB photos, Device Manager screenshot
```

## Roadmap

- Verify OFDM lock and FIC decoding on a real ensemble.
- Read MSC for a selected sub-channel (`0x3A = 0x80 | SubChId`, page MSC1).
- DAB+ superframe handling (Reed-Solomon, AU extraction) and AAC decoding via ffmpeg/faad2.
- Optional: output to a player or an ETI/EDI stream.

## Credits and license

The register sequences and tables are ported from **omri-usb**, © 2018 IRT GmbH (Fabian Sattler),
LGPL-2.1. This project is licensed under **LGPL-2.1-or-later**; see [LICENSE](LICENSE) and
[NOTICE](NOTICE).

Not affiliated with IRT, RAONTECH, XTRONS or the authors of the Android app. No third-party
binaries or app code are included in this repository.

### In plain words

Use it, copy it, change it, ship it in your own project, commercial or not. The one condition:
if you modify the files of this project and distribute them, your modified versions must stay
open source under the same license.
