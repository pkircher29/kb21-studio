"""Inland KB21 (USB 320F:5084) key remapper.

Protocol recovered by static analysis of the NT19/NX-19 configurator (see README.md).
Packets are 64 bytes on the vendor HID interface (usage page 0xFF1C):
  [0]=0x04 report id, [1:3]=sum(bytes 3..63) LE, [3]=command, [4]=length,
  [5:7]=offset LE, [7]=status (replies: 0 ok, 0xFF/0xFE error), [8:]=payload.
  cmd 1 begin, cmd 2 end, cmd 7 read, cmd 9 write.
READ view: the key table is the 384-byte region at 0x1C0..0x33F (3 bytes per key:
  type 0x20, modifier, HID usage).  WRITE offset 0 maps to that region, and the firmware
  erases the whole 384-byte region on the first chunk, so ALWAYS write all 384 bytes
  in one begin..end session.  This tool does that and verifies by read-back.

Usage:
  python kb21remap.py dump
  python kb21remap.py set INDEX USAGE_HEX [MODIFIER_HEX]   e.g. set 0 68   (Esc -> F13)
  python kb21remap.py restore BACKUP.bin
Index 3 (Fn, type 0xA0) is refused.  A backup of the full readable area is saved
before any write.
"""
import glob
import os
import sys
import time

import hid

VID, PID, VENDOR_PAGE = 0x320F, 0x5084, 0xFF1C
REGION_OFF, REGION_LEN, CHUNK = 0x1C0, 0x180, 56
READ_LEN = 1064
HERE = os.path.dirname(os.path.abspath(__file__))


def pkt(cmd, length=0, off=0, data=b""):
    p = bytearray(64)
    p[0], p[3], p[4], p[5], p[6] = 4, cmd, length, off & 255, off >> 8
    p[8:8 + len(data)] = data
    s = sum(p[3:64]) & 0xFFFF
    p[1], p[2] = s & 255, s >> 8
    return bytes(p)


class Pad:
    def __init__(self):
        paths = [d["path"] for d in hid.enumerate(VID, PID) if d["usage_page"] == VENDOR_PAGE]
        if not paths:
            raise SystemExit("KB21 vendor interface not found (plug it in by USB-C cable)")
        self.h = hid.device()
        self.h.open_path(paths[0])

    def xfer(self, p):
        self.h.write(p)
        r = bytes(self.h.read(64, 1500))
        if len(r) < 64 or r[3] != p[3] or r[7] in (0xFF, 0xFE):
            raise RuntimeError(f"bad reply to cmd {p[3]}: {r[:9].hex(' ')}")
        return r

    def read_all(self):
        b = b""
        for off in range(0, READ_LEN + CHUNK, CHUNK):
            b += self.xfer(pkt(7, CHUNK, off))[8:64]
            if len(b) >= READ_LEN:
                break
        return b[:READ_LEN]

    def write_region(self, region):
        assert len(region) == REGION_LEN
        self.xfer(pkt(1))
        for off in range(0, REGION_LEN, CHUNK):
            n = min(CHUNK, REGION_LEN - off)
            self.xfer(pkt(9, n, off, region[off:off + n]))
        self.xfer(pkt(2))


def backup(data):
    name = os.path.join(HERE, time.strftime("backup-%Y%m%d-%H%M%S.bin"))
    open(name, "wb").write(data)
    return name


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    pad = Pad()
    cur = pad.read_all()
    region = cur[REGION_OFF:REGION_OFF + REGION_LEN]
    if cmd == "dump":
        for i in range(0, 22):
            e = region[i * 3:i * 3 + 3]
            print(f"{i:2d}: type={e[0]:02x} mod={e[1]:02x} usage={e[2]:02x}")
        return
    if cmd == "set":
        idx, usage = int(sys.argv[2]), int(sys.argv[3], 16)
        mod = int(sys.argv[4], 16) if len(sys.argv) > 4 else 0
        if region[idx * 3] != 0x20:
            raise SystemExit(f"entry {idx} is type {region[idx*3]:02x} (not a plain key); refusing")
        print("backup:", backup(cur))
        new = bytearray(region)
        new[idx * 3:idx * 3 + 3] = bytes([0x20, mod, usage])
        pad.write_region(bytes(new))
    elif cmd == "restore":
        old = open(sys.argv[2], "rb").read()
        new = old[REGION_OFF:REGION_OFF + REGION_LEN]
        print("backup:", backup(cur))
        pad.write_region(new)
    else:
        raise SystemExit(__doc__)
    after = pad.read_all()
    want = bytes(new)
    ok = after[REGION_OFF:REGION_OFF + REGION_LEN] == want
    print("verified by read-back:", ok)


if __name__ == "__main__":
    main()
