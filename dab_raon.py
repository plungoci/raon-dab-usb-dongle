#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
#
# Copyright (C) 2018 IRT GmbH (original C++ RaonTunerInput, author Fabian Sattler)
# Copyright (C) 2026 raon-dab-usb-dongle contributors (Python port, bridge ACK handling, FIC parser)
"""
dab_raon.py - minimal user-space driver for the "DAB USB Dongle" 16C0:05DC
(RAONTECH DAB/T-DMB receiver behind a USB full-speed MCU bridge).

Python port of the register sequences in omri-usb (raontunerinput.cpp, IRT GmbH,
LGPL-2.1), adapted to the bridge firmware found on these sticks, which ACKs every
register write with 0xA1 and answers reads with 0xA2 + 3 header bytes + data.

Requirements (Windows): Zadig -> WinUSB on "DAB USB Dongle", then
    pip install pyusb libusb-package
(Linux: pip install pyusb, plus a udev rule or root.)

Usage:
    python dab_raon.py init                 # initialise and run sanity checks
    python dab_raon.py scan                 # scan Band III for ensembles
    python dab_raon.py tune 12C             # tune a channel and list services
    python dab_raon.py tune 12C --dump fic.bin --seconds 30
    add -v for a register-level USB log
"""
import argparse
import sys
import time

import usb.core
import usb.util

try:
    import libusb_package
    _BACKEND = libusb_package.get_libusb1_backend()
except ImportError:  # on Linux the system libusb works as well
    _BACKEND = None

VID, PID = 0x16C0, 0x05DC
EP_OUT, EP_IN = 0x02, 0x82

# register pages
PAGE_COMM, PAGE_FM, PAGE_HOST, PAGE_DD = 0x04, 0x06, 0x07, 0x09
PAGE_FIC, PAGE_MSC1, PAGE_RF = 0x0A, 0x0C, 0x0F

INT_E_STATL, INT_E_STATH, INT_E_UCLRL = 0x33, 0x34, 0x35
FIC_E_INT = 0x01

# --------------------------------------------------------------------------
# Tables (from raontunerinput.h / global_definitions.h)
# --------------------------------------------------------------------------
CHANNELS = [
    ("5A", 174928), ("5B", 176640), ("5C", 178352), ("5D", 180064),
    ("6A", 181936), ("6B", 183648), ("6C", 185360), ("6D", 187072),
    ("7A", 188928), ("7B", 190640), ("7C", 192352), ("7D", 194064),
    ("8A", 195936), ("8B", 197648), ("8C", 199360), ("8D", 201072),
    ("9A", 202928), ("9B", 204640), ("9C", 206352), ("9D", 208064),
    ("10A", 209936), ("10N", 210096), ("10B", 211648), ("10C", 213360),
    ("10D", 215072), ("11A", 216928), ("11N", 217088), ("11B", 218640),
    ("11C", 220352), ("11D", 222064), ("12A", 223936), ("12N", 224096),
    ("12B", 225648), ("12C", 227360), ("12D", 229072), ("13A", 230784),
    ("13B", 232496), ("13C", 234208), ("13D", 235776), ("13E", 237488),
    ("13F", 239200),
]

ADC_8, ADC_8192, ADC_9, ADC_96 = 0, 1, 2, 3
ADC_CLK_SYN = [
    [0x08, 0x01, 0x13, 0x25, 0x06, 0x7D, 0xB4],  # 8 MHz     (ref 24.576 MHz)
    [0x06, 0x01, 0x0F, 0x27, 0x07, 0x60, 0xB8],  # 8.192 MHz
    [0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF],  # 9 MHz (unsupported)
    [0x0C, 0x01, 0x1F, 0x27, 0x06, 0xE1, 0xB8],  # 9.6 MHz
]
ADC_TYPE = [
    ADC_8192, ADC_96, ADC_8192, ADC_96, ADC_8192, ADC_96, ADC_8192, ADC_8192,
    ADC_8, ADC_8192, ADC_8192, ADC_8192, ADC_8, ADC_8192, ADC_8192, ADC_8,
    ADC_8192, ADC_8, ADC_8192, ADC_96, ADC_8192, ADC_8192, ADC_8192, ADC_8,
    ADC_8192, ADC_96, ADC_8192, ADC_8192, ADC_8192, ADC_8, ADC_8192, ADC_8,
    ADC_8, ADC_8192, ADC_8, ADC_8192, ADC_8192, ADC_8, ADC_8192, ADC_8,
    ADC_8192,
]
PLL_NF = [
    0x38F3D55, 0x3982800, 0x3A112AA, 0x3A9FD55, 0x3B3BD55, 0x3BCA800, 0x3C592AA,
    0x3CE7D55, 0x3D82800, 0x3E112AA, 0x3E9FD55, 0x3F2E800, 0x3FCA800, 0x40592AA,
    0x40E7D55, 0x4176800, 0x42112AA, 0x429FD55, 0x432E800, 0x43BD2AA, 0x44592AA,
    0x4466800, 0x44E7D55, 0x4576800, 0x46052AA, 0x469FD55, 0x46AD2AA, 0x472E800,
    0x47BD2AA, 0x484BD55, 0x48E7D55, 0x48F52AA, 0x4976800, 0x4A052AA, 0x4A93D55,
    0x4B22800, 0x4BB12AA, 0x4C3FD55, 0x4CC2800, 0x4D512AA, 0x4DDFD55,
]
assert len(CHANNELS) == len(ADC_TYPE) == len(PLL_NF) == 41


def hexs(b):
    return " ".join(f"{x:02X}" for x in b)


# --------------------------------------------------------------------------
# USB layer: MCU bridge -> Raon registers
# --------------------------------------------------------------------------
class RaonUsb:
    def __init__(self, verbose=False):
        self.v = verbose
        kw = {"backend": _BACKEND} if _BACKEND else {}
        self.d = usb.core.find(idVendor=VID, idProduct=PID, **kw)
        if self.d is None:
            sys.exit("Device 16C0:05DC not found (is the WinUSB driver installed with Zadig?)")
        self.d.set_configuration()
        usb.util.claim_interface(self.d, 0)
        self._page = None
        self.drain()

    def _rx(self, size=4096, timeout=500):
        try:
            return bytes(self.d.read(EP_IN, size, timeout=timeout))
        except usb.core.USBTimeoutError:
            return None

    def drain(self):
        while (r := self._rx(timeout=100)) is not None:
            if self.v:
                print("   [drain]", hexs(r))

    def raw(self, payload, timeout=300):
        """Send an arbitrary command and return every packet that comes back."""
        self.d.write(EP_OUT, bytes(payload))
        out = []
        while (r := self._rx(timeout=timeout)) is not None:
            out.append(r)
        if self.v:
            print(f"   TX {hexs(payload):<20} RX {[hexs(r) for r in out]}")
        return out

    def wr(self, reg, val):
        self.d.write(EP_OUT, bytes([0x21, 0x00, 0x00, 0x02, reg & 0xFF, val & 0xFF]))
        ack = self._rx(64, 500)
        if ack != b"\xA1":
            raise IOError(f"write reg {reg:#04x}: unexpected ACK {ack!r}")
        if self.v:
            print(f"   W p{self._page:02X}:{reg:02X} = {val:02X}")

    def page(self, p):
        if p != self._page:
            self._page = p
            self.wr(0x03, p)

    def read_block(self, reg, length, timeout=1000):
        """Read `length` bytes from register/port `reg` (16-bit little-endian length)."""
        self.d.write(EP_OUT, bytes([0x22, 0x00, length & 0xFF, (length >> 8) & 0xFF, reg]))
        buf = b""
        t_end = time.time() + timeout / 1000
        while len(buf) < 4 + length and time.time() < t_end:
            r = self._rx(4096, timeout)
            if r is None:
                break
            if not buf and r == b"\xA1":  # stray write ACK
                continue
            buf += r
        if len(buf) < 4 or buf[0] != 0xA2:
            raise IOError(f"read {reg:#04x}/{length}: invalid response {hexs(buf[:16])}")
        return buf[4:]

    def rd(self, reg):
        data = self.read_block(reg, 1)
        if self.v:
            print(f"   R p{self._page:02X}:{reg:02X} -> {data[0]:02X}")
        return data[0]


# --------------------------------------------------------------------------
# Raon tuner (port of raontunerinput.cpp)
# --------------------------------------------------------------------------
class RaonTuner:
    def __init__(self, usbdev):
        self.u = usbdev

    def sr(self, pairs):
        for reg, val in pairs:
            self.u.wr(reg, val)

    def power_up(self):
        for _ in range(100):
            self.u.page(PAGE_HOST)
            self.u.wr(0x7D, 0x06)
            if self.u.rd(0x7D) == 0x06:
                return True
        return False

    def _adc_clock(self, t):
        masks = [(0xE8, 0x46 & 0xC0), (0xE9, 0x54 & 0xF0), (0xEA, 0x07 & 0xC0),
                 (0xEB, 0x27 & 0xC0), (0xEC, 0x1E & 0xC0), (0xED, 0x00), (0xEE, 0x00)]
        self.u.page(PAGE_RF)
        for i, (reg, m) in enumerate(masks):
            self.u.wr(reg, m | ADC_CLK_SYN[t][i])
        for _ in range(10):
            if self.u.rd(0x15) & 0x01:
                return True
        return False

    def initialize(self):
        if not self.power_up():
            raise RuntimeError("Power-up failed (register 0x7D does not read back)")

        # configurePowerType
        self.u.page(PAGE_RF)
        self.sr([(0x54, 0x1C), (0x52, 0x07), (0x30, 0xF0 | (0x02 << 1)), (0x2F, 0x61 | 0x10)])

        # configureAddClock
        adc_ok = self._adc_clock(ADC_8)

        # tdmbInitTop
        self.u.page(PAGE_FM)
        self.sr([(0x07, 0x08), (0x05, 0x17), (0x06, 0x10), (0x0A, 0x00)])

        # tdmbInitComm
        self.u.page(PAGE_COMM)
        self.sr([(0x10, 0x91), (0xE1, 0x00), (0x35, 0x7B), (0x3B, 0x3C), (0x36, 0x68),
                 (0x3A, 0x44), (0x3C, 0x20), (0x3D, 0x0B), (0x3D, 0x09), (0xA6, 0x30),
                 (0xAA, 0x01), (0xAF, 0x07)])

        # tdmbInitHost
        self.u.page(PAGE_HOST)
        self.sr([(0x10, 0x00), (0x13, 0x16), (0x14, 0x00), (0x19, 0x0A)] +
                [(r, 0x00) for r in range(0xF0, 0xF9)] + [(0xFB, 0xFF)])

        # tdmbInitOfdm
        self.u.page(PAGE_FM)
        self.sr([(0x12, 0x04), (0x13, 0x72), (0x14, 0x63), (0x15, 0x64), (0x16, 0x6C),
                 (0x38, 0x01), (0x1A, 0xB4), (0x20, 0x5B), (0x25, 0x09), (0x44, 0x09),
                 (0x46, 0xA0), (0x47, 0x0F), (0x48, 0xB8), (0x49, 0x0B), (0x54, 0x58),
                 (0x55, 0x06), (0x56, 0x10), (0x59, 0x51), (0x5A, 0x1C), (0x6D, 0x00),
                 (0x8B, 0x34), (0x6A, 0x1C), (0x6B, 0x2D), (0x85, 0x32), (0x8D, 0x0C),
                 (0x8E, 0x01), (0x33, 0x01 << 1), (0x53, 0x06), (0x6F, 0x03), (0xBA, 0x08)])
        self.u.page(PAGE_COMM)
        self.u.wr(0x6A, 0x01)
        self.u.page(PAGE_FM)
        self.sr([(0x3C, 0x4B), (0x3D, 0x37), (0x3E, 0x89), (0x3F, 0x41), (0x40, 0x8F),
                 (0x41, 0xC2), (0x42, 0xF5), (0x43, 0x00), (0x94, 0x08), (0x98, 0x05),
                 (0x99, 0x03), (0x9B, 0xCF), (0x9C, 0x10), (0x9D, 0x1C), (0x9F, 0x32),
                 (0xA0, 0x90), (0xA2, 0xA0), (0xA3, 0x08), (0xA4, 0x01), (0xA8, 0xF6),
                 (0xA9, 0x89), (0xAA, 0x0C), (0xAB, 0x32), (0xAC, 0x14), (0xAD, 0x09),
                 (0xAE, 0xFF), (0xEB, 0x6B), (0x93, 0x10), (0x94, 0x29), (0xA2, 0x50),
                 (0xA4, 0x02), (0xAF, 0x01)])

        # tdmbInitFEC
        self.u.page(PAGE_DD)
        self.sr([(0x80, 0x80), (0x81, 0xFF), (0x87, 0x07), (0x45, 0xA1), (0xDD, 0xD0),
                 (0x39, 0x07), (0xE6, 0x10), (0xA5, 0xA0)])

        # rtvResetMemoryFIC + rtvOEMConfigureInterrupt
        self.sr([(0x46, 0x00), (0x09, 0x00), (0x0B, 0x00)])
        self.u.page(PAGE_HOST)
        self.sr([(0x28, 0x01), (0x2A, 0x13)])

        # rtvStreamDisable + rtvConfigureHostIF
        self.sr([(0x29, 0x08), (0x77, 0x14), (0x04, 0x28), (0x0C, 0xF5)])

        # rtvRFInitilize
        self.u.page(PAGE_RF)
        self.sr([(0x27, 0x96), (0x2B, 0x88), (0x2D, 0xEC), (0x2E, 0xB0), (0x31, 0x04),
                 (0x34, 0xF8), (0x35, 0x14), (0x3A, 0x62), (0x3B, 0x74), (0x3C, 0xA8),
                 (0x43, 0x36), (0x44, 0x70), (0x46, 0x07), (0x49, 0x1F), (0x4A, 0x50),
                 (0x4B, 0x80), (0x53, 0x20), (0x55, 0xD6), (0x5A, 0x83), (0x60, 0x13),
                 (0x6B, 0x85), (0x6E, 0x88), (0x6F, 0x78), (0x72, 0xF0), (0x73, 0xCA),
                 (0x77, 0x80), (0x78, 0x47), (0x84, 0x80), (0x85, 0x90), (0x86, 0x80),
                 (0x87, 0x98), (0x8A, 0xF6), (0x8B, 0x80), (0x8C, 0x75), (0x8F, 0xF9),
                 (0x90, 0x91), (0x93, 0x2D), (0x94, 0x23), (0x99, 0x77), (0x9A, 0x2D),
                 (0x9B, 0x1E), (0x9C, 0x47), (0x9D, 0x3A), (0x9E, 0x03), (0x9F, 0x1E),
                 (0xA0, 0x22), (0xA1, 0x33), (0xA2, 0x51), (0xA3, 0x36), (0xA4, 0x0C),
                 (0xAE, 0x37), (0xB5, 0x9B), (0xBD, 0x45), (0xBE, 0x68), (0xBF, 0x5C),
                 (0xC0, 0x33), (0xC1, 0xCA), (0xC2, 0x43), (0xC3, 0x90), (0xC4, 0xEC),
                 (0xC5, 0x17), (0xC6, 0xDA), (0xC7, 0x41), (0xC8, 0x49), (0xC9, 0xBC),
                 (0xCA, 0x3A), (0xCB, 0x20), (0xCC, 0x43), (0xCD, 0xA6), (0xCE, 0x4C),
                 (0xCF, 0x1F), (0xD0, 0x8D), (0xD1, 0x3D), (0xD2, 0xDF), (0xD3, 0xA4),
                 (0xD4, 0x30), (0xD5, 0x00), (0xD6, 0x41), (0xD7, 0x81), (0xD8, 0xD0),
                 (0xD9, 0x00), (0xDA, 0x00), (0xDB, 0x41), (0xDC, 0x6D), (0xDD, 0xAC),
                 (0xDE, 0x39), (0xDF, 0x4E), (0xE0, 0x43), (0xE1, 0xA0), (0xE2, 0x4C),
                 (0xE3, 0x1D), (0xE4, 0x99), (0xE5, 0x3B), (0xE6, 0x00), (0xE7, 0x0D),
                 (0xA5, 0x00), (0xE9, 0x41), (0xAE, 0x77), (0xE9, 0x51),
                 (0x37, 0x3B), (0x39, 0x2C)])
        chk = (self.u.rd(0x10) << 8) | self.u.rd(0x11)
        if chk != 0xFFFF:
            self.sr([(0x2C, 0x48), (0x47, 0xE0), (0x35, 0x04), (0x2A, 0x05), (0x2D, 0x8C), (0x61, 0x25)])
        else:
            self.sr([(0x2C, 0xC8), (0x47, 0xB0), (0x35, 0x04), (0x2A, 0x07), (0x2D, 0xEC), (0x61, 0x2A)])
        self.u.wr(0x6B, 0xC5)

        # rtvRfSpecial: commands for the bridge MCU itself (not chip registers); answers:
        # 0x10 -> 90 00 00 00 (ACK), 0x00 -> 80 "DAB" (signature), 0x01 -> 81 00 00 04 (version?)
        special = [self.u.raw(c) for c in ([0x10, 0, 0, 1], [0, 0, 0, 0], [1, 0, 0, 0])]

        # setupMscThreshold (2048) + setupMemoryFIC
        self.u.page(PAGE_DD)
        self.sr([(0x56, 0x08), (0x57, 0x00), (0x46, 0x14), (0x46, 0x16)])
        return {"adc_lock": adc_ok, "rf_check": chk, "rf_special": special}

    def soft_reset(self):
        self.u.page(PAGE_FM)
        self.u.wr(0x10, 0x48)
        time.sleep(0.01)
        self.u.wr(0x10, 0xC9)

    def tune(self, idx):
        """Tune to CHANNELS[idx]. Returns True if the RF PLL reports lock."""
        if not self._adc_clock(ADC_TYPE[idx]):
            print("   ! ADC clock unlock")
        t = ADC_TYPE[idx]
        regs = {
            ADC_8:    (0x01, [0x4B, 0x37, 0x89, 0x41], [0x8F, 0xC2, 0xF5, 0x00]),
            ADC_8192: (0x01, [0x00, 0x00, 0x00, 0x40], [0x00, 0x00, 0xF0, 0x00]),
            ADC_9:    (0x01, [0xB5, 0x14, 0x41, 0x3A], [0x0D, 0x74, 0xDA, 0x00]),
            ADC_96:   (0x31, [0x69, 0x03, 0x9D, 0x36], [0xCC, 0xCC, 0xCC, 0x00]),
        }[t]
        self.u.page(PAGE_COMM)
        self.u.wr(0x6A, regs[0])
        self.u.page(PAGE_FM)
        self.sr(list(zip(range(0x3C, 0x40), regs[1])) + [(0x54, 0x58)] +
                list(zip(range(0x40, 0x44), regs[2])))

        nf = PLL_NF[idx]
        self.u.page(PAGE_RF)
        self.sr([(0x23, (nf >> 22) & 0xFF), (0x24, (nf >> 14) & 0xFF),
                 (0x25, (nf >> 5) & 0xFF), (0x26, ((nf & 0x3F) << 2) | 1)])
        time.sleep(0.5)
        self.u.wr(0x20, 0x00)
        pll_locked = bool(self.u.rd(0x15) & 0x02)
        self.soft_reset()
        return pll_locked

    def lock_status(self):
        self.u.page(PAGE_DD)
        ofdm = bool(self.u.rd(0x37) & 0x01)
        fec = (self.u.rd(0xFB) & 0x03) == 0x03
        return ofdm, fec

    def read_fic(self):
        """Return a list of 32-byte FIBs if new FIC data is available, else []."""
        self.u.page(PAGE_DD)
        if not (self.u.rd(INT_E_STATL) & FIC_E_INT):
            return []
        self.u.page(PAGE_FIC)
        data = self.u.read_block(0x10, 384)
        self.u.page(PAGE_DD)
        self.u.wr(INT_E_UCLRL, 0x01)
        return [data[i:i + 32] for i in range(0, len(data) - 31, 32)]


# --------------------------------------------------------------------------
# Minimal FIC parser (ETSI EN 300 401)
# --------------------------------------------------------------------------
def crc16_ccitt(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc ^ 0xFFFF


EEP_DIV = {(0, 0): (12, 8), (0, 1): (8, 8), (0, 2): (6, 8), (0, 3): (4, 8),
           (1, 0): (27, 32), (1, 1): (21, 32), (1, 2): (18, 32), (1, 3): (15, 32)}


class Fic:
    def __init__(self):
        self.ensemble = None
        self.eid = None
        self.labels = {}     # SId -> label
        self.services = {}   # SId -> [(subch, ascty)]
        self.subch = {}      # SubChId -> descriere
        self.fib_ok = self.fib_bad = 0

    @staticmethod
    def _label(b):
        return b.decode("latin-1", "replace").rstrip()

    def feed_fib(self, fib):
        if len(fib) != 32:
            return
        if crc16_ccitt(fib[:30]) != (fib[30] << 8 | fib[31]):
            self.fib_bad += 1
            return
        self.fib_ok += 1
        i = 0
        while i < 30 and fib[i] != 0xFF:
            ftype, flen = fib[i] >> 5, fib[i] & 0x1F
            body = fib[i + 1:i + 1 + flen]
            i += 1 + flen
            if not body:
                continue
            try:
                if ftype == 0:
                    self._fig0(body)
                elif ftype == 1:
                    self._fig1(body)
            except IndexError:
                pass

    def _fig0(self, b):
        pd, ext = (b[0] >> 5) & 1, b[0] & 0x1F
        d = b[1:]
        if ext == 1:  # sub-channel organisation
            j = 0
            while j + 3 <= len(d):
                sc = d[j] >> 2
                start = ((d[j] & 3) << 8) | d[j + 1]
                if d[j + 2] & 0x80:  # long form (EEP)
                    opt, lvl = (d[j + 2] >> 4) & 7, (d[j + 2] >> 2) & 3
                    size = ((d[j + 2] & 3) << 8) | d[j + 3]
                    div, k = EEP_DIV.get((opt, lvl), (0, 0))
                    kbps = size // div * k if div else "?"
                    self.subch[sc] = f"start {start}, {size} CU, EEP {lvl + 1}-{'AB'[opt & 1]}, {kbps} kbps"
                    j += 4
                else:
                    self.subch[sc] = f"start {start}, UEP table {d[j + 2] & 0x3F}"
                    j += 3
        elif ext == 2 and pd == 0:  # services -> components
            j = 0
            while j + 3 <= len(d):
                sid = (d[j] << 8) | d[j + 1]
                n = d[j + 2] & 0x0F
                comps = []
                for c in range(n):
                    c0, c1 = d[j + 3 + 2 * c], d[j + 4 + 2 * c]
                    if (c0 >> 6) == 0:  # MSC stream audio
                        comps.append((c1 >> 2, c0 & 0x3F))
                self.services[sid] = comps
                j += 3 + 2 * n

    def _fig1(self, b):
        ext = b[0] & 0x07
        if ext == 0 and len(b) >= 19:
            self.eid = (b[1] << 8) | b[2]
            self.ensemble = self._label(b[3:19])
        elif ext == 1 and len(b) >= 19:
            self.labels[(b[1] << 8) | b[2]] = self._label(b[3:19])

    def report(self):
        print(f"\n  Ensemble: {self.ensemble or '?'}  (EId {self.eid:#06x})" if self.eid
              else "\n  Ensemble: ?")
        print(f"  FIBs: {self.fib_ok} OK, {self.fib_bad} with bad CRC")
        for sid in sorted(set(self.labels) | set(self.services)):
            comps = self.services.get(sid, [])
            desc = ", ".join(
                f"subch {sc} {'DAB+' if ty == 63 else 'DAB (MP2)' if ty == 0 else f'ASCTy {ty}'}"
                + (f" [{self.subch[sc]}]" if sc in self.subch else "")
                for sc, ty in comps) or "no audio component"
            print(f"    {sid:04X}  {self.labels.get(sid, '?'):<16}  {desc}")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def channel_index(name):
    for i, (n, _) in enumerate(CHANNELS):
        if n.upper() == name.upper():
            return i
    sys.exit(f"Unknown channel: {name}. Valid: {', '.join(n for n, _ in CHANNELS)}")


def wait_lock(tuner, seconds):
    t_end = time.time() + seconds
    ofdm = fec = False
    while time.time() < t_end:
        ofdm, fec = tuner.lock_status()
        if ofdm and fec:
            break
        time.sleep(0.1)
    return ofdm, fec


def collect_fic(tuner, seconds, dump=None):
    fic = Fic()
    t_end = time.time() + seconds
    while time.time() < t_end:
        fibs = tuner.read_fic()
        for f in fibs:
            fic.feed_fib(f)
            if dump:
                dump.write(f)
        if not fibs:
            time.sleep(0.02)
    return fic


def main():
    ap = argparse.ArgumentParser(description="DAB driver for the Raon USB stick 16C0:05DC")
    ap.add_argument("cmd", choices=["init", "scan", "tune"])
    ap.add_argument("channel", nargs="?", help="e.g. 12C (for tune)")
    ap.add_argument("--seconds", type=float, default=15, help="seconds to collect FIC after lock")
    ap.add_argument("--lock-timeout", type=float, default=3, help="seconds to wait for OFDM/FEC lock")
    ap.add_argument("--dump", help="write raw FIBs to a file")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    u = RaonUsb(verbose=a.verbose)
    tuner = RaonTuner(u)
    t0 = time.time()
    info = tuner.initialize()
    print(f"Init OK in {time.time() - t0:.1f}s  | ADC lock: {info['adc_lock']}"
          f" | RF check: {info['rf_check']:#06x}")
    print("rtvRfSpecial:", [[hexs(r) for r in resp] for resp in info["rf_special"]])

    if a.cmd == "init":
        return

    if a.cmd == "tune":
        if not a.channel:
            sys.exit("Specify a channel, e.g. python dab_raon.py tune 12C")
        idx = channel_index(a.channel)
        name, f = CHANNELS[idx]
        pll = tuner.tune(idx)
        print(f"Tuned {name} ({f / 1000:.3f} MHz), PLL RF: {'lock' if pll else 'UNLOCK'}")
        ofdm, fec = wait_lock(tuner, max(a.lock_timeout, 5))
        print(f"OFDM lock: {ofdm}  FEC lock: {fec}")
        if not (ofdm and fec):
            print("No usable DAB signal on this channel.")
            return
        dump = open(a.dump, "wb") if a.dump else None
        try:
            collect_fic(tuner, a.seconds, dump).report()
        finally:
            if dump:
                dump.close()
        return

    # scan
    found = []
    for idx, (name, f) in enumerate(CHANNELS):
        pll = tuner.tune(idx)
        ofdm, fec = wait_lock(tuner, a.lock_timeout)
        state = "ENSEMBLE" if ofdm and fec else "ofdm" if ofdm else "-"
        print(f"{name:>4} {f / 1000:8.3f} MHz  PLL:{'ok' if pll else '--'}  {state}")
        if ofdm and fec:
            fic = collect_fic(tuner, min(a.seconds, 6))
            fic.report()
            found.append((name, fic.ensemble))
    print("\nFound:", found or "no ensembles")


if __name__ == "__main__":
    main()
