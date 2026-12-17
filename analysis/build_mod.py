#!/usr/bin/env python3
"""Build the "AF speed" mod: the camera's AF-speed value selects the lens' focus speed.

  camera speed value >= THRESHOLD (AF speed +5)  -> original behaviour
  camera speed value <  THRESHOLD                -> lens' own slow mode (period 0x73)

Only the focus motor is affected; the aperture path is untouched.
usage: build_mod.py   (reads ../TTARTISAN_FX_35F18_II.bin, writes ../mod/)
"""
import hashlib
import os
import struct

from decrypt import CHAIN, decrypt

HERE = os.path.dirname(os.path.abspath(__file__))
ORIG = os.path.join(HERE, "..", "TTARTISAN_FX_35F18_II.bin")
OUT = os.path.join(HERE, "..", "mod", "TTARTISAN_FX_35F18_II_MOD-slowAF1.bin")
ORIG_SHA = "eb9304dd74fda91856383d9a02e685dc3d0da2afd02731e1da30fd51ef7dcd2d"

B = 0x08004000
THRESHOLD = 3000            # X-M5 logs: AF -2 = 175, +1 = 2194, +5 = 3520
SPEEDVAR = 0x20000C00       # unused RAM above the initial stack pointer 0x20000BF8
MAGIC = 0xA55A0000          # marks SPEEDVAR as written (RAM is random at power-on)

HOOK_CAPTURE = 0x08006016   # dispatcher: stores a focus frame (codes 0x54..0x57)
BACK_CAPTURE = 0x0800601A
HOOK_SELECT = 0x0800B1EA    # motor routine: after the stock fast/slow decision
BACK_SELECT = 0x0800B1EE
CAVE_CAPTURE = 0x08018A00   # erased flash behind the image
CAVE_SELECT = 0x08018A40


def b_w(src, dst):
    """Thumb-2 B.W from src to dst."""
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and not off & 1
    s = (off >> 24) & 1
    j1 = ((~(off >> 23)) & 1) ^ s
    j2 = ((~(off >> 22)) & 1) ^ s
    return struct.pack("<HH", 0xF000 | (s << 10) | ((off >> 12) & 0x3FF),
                       0x9000 | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF))


class Asm:
    """Minimal assembler: 16/32-bit opcodes, forward branches and a literal pool."""

    def __init__(self, base):
        self.base, self.code, self.fix, self.labels = base, bytearray(), [], {}

    def pc(self):
        return self.base + len(self.code)

    def h(self, *halfwords):
        for v in halfwords:
            self.code += struct.pack("<H", v)

    def ldr_lit(self, rt, value):
        self.fix.append(("lit", len(self.code), rt, value))
        self.h(0)

    def branch(self, kind, label):
        self.fix.append((kind, len(self.code), None, label))
        self.h(0)

    def label(self, name):
        self.labels[name] = self.pc()

    def jump(self, dst):
        self.code += b_w(self.pc(), dst)

    def finish(self):
        if self.pc() & 2:
            self.h(0xBF00)
        pool = {}
        for kind, off, rt, val in self.fix:
            if kind != "lit":
                continue
            if val not in pool:
                pool[val] = self.pc()
                self.code += struct.pack("<I", val)
        for kind, off, rt, val in self.fix:
            at = self.base + off
            if kind == "lit":
                d = pool[val] - ((at + 4) & ~3)
                assert 0 <= d < 1024 and not d & 3
                op = 0x4800 | (rt << 8) | (d >> 2)
            else:
                d = self.labels[val] - (at + 4)
                assert not d & 1
                if kind == "bne":
                    assert -256 <= d < 255
                    op = 0xD100 | ((d >> 1) & 0xFF)
                elif kind == "bhs":
                    assert -256 <= d < 255
                    op = 0xD200 | ((d >> 1) & 0xFF)
                elif kind == "cbnz_r0":
                    assert 0 <= d < 127
                    op = 0xB900 | ((d >> 6) << 9) | (((d >> 1) & 0x1F) << 3)
            struct.pack_into("<H", self.code, off, op)
        return bytes(self.code)


def cave_capture():
    a = Asm(CAVE_CAPTURE)            # r0 = received word
    a.ldr_lit(1, 0x20000540)
    a.h(0x6048)                      # str  r0, [r1, #4]      (replaced instruction)
    a.h(0xF3C0, 0x1189)              # ubfx r1, r0, #6, #10   protocol code
    a.h(0x2954)                      # cmp  r1, #0x54         speed frame?
    a.branch("bne", "back")
    a.h(0x0C00)                      # lsrs r0, r0, #16       speed value
    a.ldr_lit(1, MAGIC)
    a.h(0x4308)                      # orrs r0, r1
    a.ldr_lit(1, SPEEDVAR)
    a.h(0x6008)                      # str  r0, [r1]
    a.label("back")
    a.jump(BACK_CAPTURE)
    return a.finish()


def cave_select():
    a = Asm(CAVE_SELECT)
    a.h(0x9814)                      # ldr  r0, [sp, #0x50]   motor index
    a.branch("cbnz_r0", "done")      # aperture: leave as is
    a.ldr_lit(1, SPEEDVAR)
    a.h(0x6808)                      # ldr  r0, [r1]
    a.ldr_lit(1, MAGIC)
    a.h(0x1A40)                      # subs r0, r0, r1
    a.h(0x0C01)                      # lsrs r1, r0, #16       zero only if magic matched
    a.branch("bne", "done")
    a.h(0xF640, 0x31B8)              # movw r1, #3000
    assert THRESHOLD == 3000
    a.h(0x4288)                      # cmp  r0, r1
    a.branch("bhs", "done")          # fast setting: stock behaviour
    a.h(0x2073)                      # movs r0, #0x73         slow period
    a.h(0x9013)                      # str  r0, [sp, #0x4c]
    a.ldr_lit(1, 0x20000465)
    a.h(0x2001)                      # movs r0, #1
    a.h(0x7008)                      # strb r0, [r1]          slow-mode flag
    a.label("done")
    a.h(0x2000)                      # movs r0, #0            (replaced instructions)
    a.ldr_lit(1, 0x20000588)
    a.jump(BACK_SELECT)
    return a.finish()


def encrypt(orig_file, image):
    out = bytearray(orig_file[:0x200])
    marker = orig_file[0x200:0x210]
    for o in range(0, len(image), 496):
        out += marker + bytes(CHAIN[p] for p in image[o:o + 496])
    return bytes(out)


def build():
    orig = open(ORIG, "rb").read()
    assert hashlib.sha256(orig).hexdigest() == ORIG_SHA, "unexpected input file"
    img = bytearray(decrypt(orig))
    assert encrypt(orig, img) == orig, "round trip failed"

    def patch(addr, expect, new):
        o = addr - B
        assert bytes(img[o:o + len(expect)]) == expect, f"unexpected bytes at {addr:#x}"
        img[o:o + len(new)] = new

    cap, sel = cave_capture(), cave_select()
    assert CAVE_CAPTURE + len(cap) <= CAVE_SELECT
    patch(CAVE_CAPTURE, b"\xff" * len(cap), cap)
    patch(CAVE_SELECT, b"\xff" * len(sel), sel)
    # ldr r1,=0x20000540 ; str r0,[r1,#4]
    patch(HOOK_CAPTURE, bytes.fromhex("a1494860"), b_w(HOOK_CAPTURE, CAVE_CAPTURE))
    # movs r0,#0 ; ldr r1,=0x20000588
    patch(HOOK_SELECT, bytes.fromhex("0020b149"), b_w(HOOK_SELECT, CAVE_SELECT))
    return orig, bytes(img), encrypt(orig, img)


if __name__ == "__main__":
    orig, img, mod = build()
    assert len(mod) == len(orig) and decrypt(mod) == img
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "wb").write(mod)
    base = decrypt(orig)
    diff = [i for i in range(len(img)) if img[i] != base[i]]
    runs = []
    for i in diff:
        if runs and i - runs[-1][1] <= 8:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    print("changed regions:", [f"{B+a:#010x}..{B+b:#010x}" for a, b in runs])
    print("written:", os.path.normpath(OUT))
    print("sha256:", hashlib.sha256(mod).hexdigest())
