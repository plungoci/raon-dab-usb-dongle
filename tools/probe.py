#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (C) 2026 raon-dab-usb-dongle contributors
"""
probe.py - raw protocol probe for the DAB USB Dongle (16C0:05DC).

Sends a few register commands and prints every packet the bridge returns,
draining the IN endpoint after each command. This is how the 0xA1 write-ACK
behaviour of the bridge firmware was found.

Expected output on a working stick:
    page HOST   TX 21 00 00 02 03 07   RX ['A1']
    write 7D=06 TX 21 00 00 02 7D 06   RX ['A1']
    read 7D     TX 22 00 01 00 7D      RX ['A2 00 01 00 06']
"""
import usb.core
import usb.util

try:
    import libusb_package
    KW = {"backend": libusb_package.get_libusb1_backend()}
except ImportError:
    KW = {}

d = usb.core.find(idVendor=0x16C0, idProduct=0x05DC, **KW)
if d is None:
    raise SystemExit("Device 16C0:05DC not found (WinUSB driver installed with Zadig?)")
d.set_configuration()
usb.util.claim_interface(d, 0)


def hexs(b):
    return " ".join(f"{x:02X}" for x in b)


def drain(t=200):
    out = []
    while True:
        try:
            out.append(bytes(d.read(0x82, 512, timeout=t)))
        except usb.core.USBTimeoutError:
            return out


def cmd(payload, label):
    d.write(0x02, bytes(payload))
    resp = drain()
    print(f"{label:<22} TX {hexs(payload):<20} RX", [hexs(r) for r in resp] or "nothing")
    return resp


print("leftover:", [hexs(r) for r in drain()])

cmd([0x21, 0, 0, 2, 0x03, 0x07], "page HOST")
cmd([0x21, 0, 0, 2, 0x7D, 0x06], "write 7D=06")
cmd([0x22, 0, 1, 0, 0x7D], "read 7D")

# bridge (MCU) commands used by rtvRfSpecial in omri-usb
cmd([0x10, 0, 0, 1], "bridge cmd 0x10")
cmd([0x00, 0, 0, 0], "bridge cmd 0x00")
cmd([0x01, 0, 0, 0], "bridge cmd 0x01")
