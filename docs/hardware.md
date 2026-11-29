# Hardware

Stick tested: sold as **"Universal | DAB+ Tuner | USBDAB01"** (the XTRONS USBDAB01 type) for
Android car head units. The PCB is marked `D1 V2 202208` on the receiver module.

![PCB overview](images/pcb-overview.jpg)

## Layout

- **Carrier PCB (green):** USB-A plug, ESD diodes (ESD1/ESD2), a few capacitors and the SMA antenna
  jack. The SMA centre carries 5 V for an active antenna.
- **Receiver module (black, castellated pads):**
  - **USB bridge MCU:** SSOP-28 with the marking sanded off, 24.000 MHz crystal. USB full-speed,
    vendor-specific class.
  - **Receiver chip:** QFN-40 (10 pins per side), about 5.2 × 5.2 mm, relabelled **"Super Radio"**,
    with a **24.576 MHz** crystal. The Android software drives it with the RAONTECH register set
    (RaonTunerInput in omri-usb), so it is a RAONTECH DAB/T-DMB receiver. The exact part number
    is not known.
  - SOT-23 marked `LB2K` (probably an LDO) and passives.
  - No SPI flash for the receiver; it needs no firmware download.

![Receiver module with the shield removed](images/pcb-module-shield-removed.jpg)

## USB identity

| Field | Value |
|---|---|
| VID:PID | `16C0:05DC` (the shared V-USB/obdev "libusb vendor class" ID, reused here) |
| Manufacturer string | `wshtyr@126.com` |
| Product string | `DAB USB Dongle` |
| Speed | USB 1.1, full speed (12 Mbit/s) |
| Class | `0xFF` vendor specific (device and interface) |
| Max power | 100 mA |

See [usb-descriptors.txt](usb-descriptors.txt) for the full descriptor dump (from UsbTreeView).

![Device Manager hardware IDs](images/device-manager-hwid.png)

## What it is not

- **Not an RTL-SDR.** It does not deliver I/Q samples, so it cannot be used with SDR++, SDR Console,
  SDR# or welle.io. Demodulation happens inside the receiver chip.
- **Not usable outside Band III.** The software tunes DAB Band III channels 5A–13F only.
- Even with a hypothetical I/Q mode, full-speed USB (well under 1 MB/s in practice) could not carry a
  2.048 MS/s DAB baseband stream (about 4 MB/s at 8 bit I/Q).

## Tested results (Windows 10, WinUSB via Zadig)

- Power-up check: OK (`A2 00 01 00 06`).
- Full initialisation: OK in about 1 s, ADC clock lock OK.
- RF PLL lock reported on every tested channel (5A–8B and 12C).
- OFDM/FEC lock and FIC decoding are **not tested on air yet**: there is no DAB transmission at the
  test location (Romania). The FIC parser was tested against synthetic FIBs with a mock USB device.
