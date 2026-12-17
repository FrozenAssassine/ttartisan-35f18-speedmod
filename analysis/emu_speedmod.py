#!/usr/bin/env python3
"""Emulator test for the "speed1" lens mod: real firmware routines in Unicorn.

A small model of the motor driver (PSUM/direction/INTCT latched on every VD pulse, as on
the MS41908) counts the physical motor position and checks that no VD pulse arrives while
a channel is still turning. Hardware, delays and the camera are stubbed; camera events
(new target, speed, stop, aperture) are injected at simulated times.
"""
import random
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import *

from build_mod import B, MAGIC, SPEEDVAR
from build_speedmod import build
from decrypt import decrypt
from ramdata import unpack

orig, MOD, _ = build()
STOCK = decrypt(orig)

DISPATCH, CONV, D2IZ = 0x08005190, 0x08004928, 0x0800F510
DELAY_US, DELAY_MS = 0x0800E0D0, 0x0800E0B8
REG_READ, REG_WRITE, VD, TIM_ARR = 0x0800D4E8, 0x0800D558, 0x0800AE38, 0x0800DB22
MOVE_ENTRY, MOVE_DONE, END_DONE = 0x0800C878, 0x0800C910, 0x0800C99C
STOP = 0x08000100
fails = []


def check(name, cond, detail=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not cond:
        fails.append(name)


def enc(pos):
    if pos < 0:
        return max(pos & 0xFF, 0x88)
    return 0x755 if pos >= 0x655 else pos + 0x100


def word(pos):
    return ((pos & 0xFFFF) << 16) | 0x15BE


def signed16(v):
    return v - 0x10000 if v & 0x8000 else v


class Lens:
    def __init__(self, image, start=800):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        u.mem_map(0x08000000, 0x20000)
        u.mem_map(0x20000000, 0x5000)
        u.mem_map(0x40000000, 0x30000)
        u.mem_map(0xE000E000, 0x1000)
        u.mem_write(B, image)
        u.mem_write(0x20000000, unpack(image)[0])
        self.now = 0                 # microseconds
        self.events = []             # (time, fn) sorted
        self.regs = {0x24: 0x2000, 0x29: 0x2000, 0x25: 0, 0x2A: 0}
        self.phys = [0, 0]           # motor units, focus / aperture
        self.busy = [0, 0]
        self.overlap, self.vds, self.trace, self.periods = [], [], [], []
        u.hook_add(UC_HOOK_CODE, self._stub)
        u.hook_add(UC_HOOK_MEM_READ, self._tim_done, begin=0x2000047C, end=0x2000047C)
        self.w8(0x20000464, 7)
        self.w32(0x20000424, 0x0800FDA8)
        self.w32(0x20000540, word(start))
        self.start = start
        self.until = STOP
        self.min_sp = 0x20000BF8

    def w8(self, a, v):
        self.u.mem_write(a, struct.pack("<B", v))

    def w16(self, a, v):
        self.u.mem_write(a, struct.pack("<H", v))

    def w32(self, a, v):
        self.u.mem_write(a, struct.pack("<I", v & 0xFFFFFFFF))

    def r8(self, a):
        return self.u.mem_read(a, 1)[0]

    def r16(self, a):
        return struct.unpack("<H", self.u.mem_read(a, 2))[0]

    def r32(self, a):
        return struct.unpack("<I", self.u.mem_read(a, 4))[0]

    def pos(self):
        return signed16(self.r32(0x20000540) >> 16)

    def at(self, ms, fn):
        self.events.append((ms * 1000, fn))
        self.events.sort(key=lambda e: e[0])

    def _advance(self, us):
        self.now += us
        while self.events and self.events[0][0] <= self.now:
            self.events.pop(0)[1](self)

    def _ret(self, value=None):
        if value is not None:
            self.u.reg_write(UC_ARM_REG_R0, value)
        self.u.reg_write(UC_ARM_REG_PC, self.u.reg_read(UC_ARM_REG_LR))

    def _vd(self):
        for ch, (ctl, intct) in enumerate(((0x24, 0x25), (0x29, 0x2A))):
            v = self.regs[ctl]
            psum = v & 0xFF
            if not (psum and v & 0x400):
                continue
            if self.now < self.busy[ch]:
                self.overlap.append((ch, self.now, self.busy[ch]))
            self.phys[ch] += (-2 if v & 0x100 else 2) * psum
            self.busy[ch] = self.now + self.regs[intct] * psum * 3
            if ch == 0:
                self.vds.append((self.now, self.phys[0]))
                self.periods.append(self.regs[intct])

    def _stub(self, u, addr, size, _):
        self.min_sp = min(self.min_sp, u.reg_read(UC_ARM_REG_SP))
        if addr == self.until:       # emu_start(until=) misses cached blocks
            u.emu_stop()
            return
        if addr == DELAY_US:
            us = u.reg_read(UC_ARM_REG_R0)
            self._ret()
            self._advance(us)
        elif addr == DELAY_MS:
            ms = u.reg_read(UC_ARM_REG_R0)
            self._ret()
            self._advance(ms * 1000)
        elif addr == REG_READ:
            reg = u.reg_read(UC_ARM_REG_R0)
            self._ret(self.regs.get(reg, 0x2000))
        elif addr == REG_WRITE:
            reg, val = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            self.regs[reg] = val
            self.trace.append((reg, val))
            self._ret()
        elif addr == VD:
            if u.reg_read(UC_ARM_REG_R0):
                self._vd()
        elif addr == TIM_ARR:
            self._advance(u.reg_read(UC_ARM_REG_R1) + 1)

    def _tim_done(self, u, *_):
        u.mem_write(0x2000047C, b"\x01")

    def _run(self, start, until):
        self.u.reg_write(UC_ARM_REG_SP, 0x20000BF8 - 0x40)
        self.until = until
        self.u.emu_start(start | 1, STOP, count=60_000_000)
        assert self.u.reg_read(UC_ARM_REG_PC) == until, f"stuck at {self.u.reg_read(UC_ARM_REG_PC):#x}"

    def call(self, fn, *args):
        for reg, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            self.u.reg_write(reg, v & 0xFFFFFFFF)
        self.u.reg_write(UC_ARM_REG_LR, STOP | 1)
        self._run(fn, STOP)
        return self.u.reg_read(UC_ARM_REG_R0)

    def motor_units(self, a, b):
        """(a - b) in motor units by the firmware's own conversion."""
        self.call(CONV, enc(a), enc(b), 0)
        lo, hi = self.u.reg_read(UC_ARM_REG_R0), self.u.reg_read(UC_ARM_REG_R1)
        return struct.unpack("<d", struct.pack("<II", lo, hi))[0]

    def move(self, target):
        """The real main-loop section: compute steps, call the motor, finish the move."""
        cur = self.r32(0x20000540)
        for a in (0x20000548, 0x2000054C):
            self.w32(a, word(target))
        self.w8(0x20000568, 1)
        self.u.reg_write(UC_ARM_REG_SB, enc(signed16(cur >> 16)))
        self.u.reg_write(UC_ARM_REG_R4, enc(target))
        self._run(MOVE_ENTRY, MOVE_DONE)
        self.done_at = self.now
        self._run(MOVE_DONE, END_DONE)

    def follow(self, target):
        """Main loop: keep moving while the committed target differs from the position."""
        self.move(target)
        while True:
            want = signed16(self.r32(0x2000054C) >> 16)
            if want != self.pos():
                self.move(want)
            elif self.events:
                self._advance(max(self.events[0][0] - self.now, 1))
            else:
                return


def speed(v, magic=MAGIC):
    return lambda lens: lens.w32(SPEEDVAR, magic | v)


def target(p):
    return lambda lens: lens.w32(0x2000054C, word(p))


def lens(image=MOD, v=None, start=800, magic=MAGIC):
    l = Lens(image, start)
    if v is not None:
        speed(v, magic)(l)
    return l


def physical_ok(l, end, slack=3):
    """Physical motor travel equals the distance start -> end."""
    want = l.motor_units(l.start, end)                   # positive = towards smaller positions
    return abs(l.phys[0] - want) <= slack, f"motor {l.phys[0]}, expected {want:.1f}"


print("1) speed word through the real dispatcher")
for v in (55, 2194, 0x7FFF):
    s, m = Lens(STOCK), Lens(MOD)
    for x in (s, m):
        for f in ((v << 16) | (0x54 << 6), (0x10 << 16) | (0x55 << 6), (800 << 16) | (0x56 << 6)):
            x.w32(0x2000037C, f)
            x.w32(0x20000384, 0x08000000)
            x.call(DISPATCH)
    check(f"speed {v} stored, stock variables identical",
          m.r32(SPEEDVAR) == MAGIC | v and s.u.mem_read(0x20000000, 0x800) == m.u.mem_read(0x20000000, 0x800))

print("2) without a usable speed word: exactly the stock routine")
for name, v, magic in (("none received", None, MAGIC), ("0x7fff", 0x7FFF, MAGIC),
                       ("zero", 0, MAGIC), ("random RAM", 175, 0x12340000)):
    for dst in (200, 780, 1500):
        s = lens(STOCK)
        m = lens(MOD, v, magic=magic)
        s.move(dst)
        m.move(dst)
        if not (s.trace == m.trace and s.phys == m.phys and s.now == m.now and s.pos() == m.pos()):
            check(f"{name} -> {dst}", False, f"{s.phys} {m.phys} {s.now} {m.now}")
    check(f"{name}: identical driver writes, timing, position", not any(name in f for f in fails))
s = lens(STOCK)
s.move(200)
ok, d = physical_ok(s, 200, 4)
check("driver model agrees with the stock move", ok and not s.overlap, d)

print("3) long move 1100 -> 300 at the camera's speed values")
s = lens(STOCK, start=1100)
s.move(300)
print(f"       stock: {s.done_at / 1000:.0f} ms = {800e6 / s.done_at:.0f} units/s (plus 22 ms sync wait)")
for v in (55, 175, 919, 2194, 3520, 30000):
    m = lens(MOD, v, start=1100)
    m.move(300)
    got = 800e6 / m.done_at
    ok, d = physical_ok(m, 300)
    check(f"speed {v}: arrives, motor matches", ok and m.pos() == 300 and not m.overlap,
          f"{m.done_at / 1000:.0f} ms = {got:.0f} units/s, {d}, overlaps {len(m.overlap)}")
    if v <= 2194:
        check(f"speed {v}: rate within 25 % of the request", 0.75 * v <= got <= 1.1 * v, f"{got:.0f}")
    cruise = min(p for p in m.periods)
    check(f"speed {v}: never faster than stock (INTCT >= 40), 16 bit", cruise >= 40 and max(m.periods) <= 0xFFFF,
          f"INTCT {min(m.periods)}..{max(m.periods)}")
    check(f"speed {v}: coils off at the end", m.regs[0x24] & 0x4FF == 0 and m.regs[0x23] == 0)

print("4) random moves over the whole range")
rng = random.Random(1)
bad = []
for i in range(150):
    a, b = rng.randint(-120, 1621), rng.randint(-120, 1621)
    if i % 3 == 0:
        b = max(-120, min(1621, a + rng.randint(-40, 40)))
    v = rng.choice((55, 175, 919, 2194, 3520)) if abs(a - b) < 300 else rng.choice((919, 2194, 3520))
    m = lens(MOD, v, start=a)
    m.move(b)
    ok, d = physical_ok(m, b)
    if not (ok and m.pos() == b and not m.overlap):
        bad.append((a, b, v, m.pos(), d, len(m.overlap)))
check("150 random moves: end position and motor travel exact", not bad, str(bad[:3]))

print("5) new target while moving")
for name, events, end, v in (
        ("extend", [(200, target(200))], 200, 919),
        ("shorten", [(200, target(600))], 600, 919),
        ("reverse", [(300, target(1400))], 1400, 919),
        ("reverse twice", [(200, target(1400)), (500, target(100))], 100, 919),
        ("reverse at full speed", [(30, target(1400)), (90, target(100))], 100, 3520),
        ("speed up", [(300, speed(3520))], 300, 175),
        ("slow down", [(40, speed(175))], 300, 3520),
):
    m = lens(MOD, v, start=1100)
    for ms, fn in events:
        m.at(ms, fn)
    m.move(300)
    ok, d = physical_ok(m, end, 4)
    check(f"{name}: ends at {end}", ok and m.pos() == end and not m.overlap,
          f"{m.done_at / 1000:.0f} ms, {d}")

# how fast a reversal is obeyed: first focus VD that moves the other way
m = lens(MOD, 919, start=1100)
m.at(300, target(1400))
m.move(300)
turn = next((t for (t, p), (_, q) in zip(m.vds[1:], m.vds) if (p - q) * (m.vds[1][1] - m.vds[0][1]) < 0), None)
check("reversal obeyed within 40 ms", turn is not None and turn - 300_000 <= 40_000,
      f"{(turn - 300_000) / 1000:.1f} ms" if turn else "never")

# camera-side ramp: many small targets, one every 4 ms
m = lens(MOD, 919, start=1100)
for i in range(1, 201):
    m.at(4 * i, target(1100 - 3 * i))
m.follow(1097)
ok, d = physical_ok(m, 500, 4)
check("200 small targets in 800 ms: ends on the last one", ok and m.pos() == 500 and not m.overlap,
      f"{m.done_at / 1000:.0f} ms, {d}")

print("6) stop while moving")
for v, ms in ((55, 3000), (55, 12000), (175, 400), (919, 300), (3520, 60)):
    m = lens(MOD, v, start=1100)
    seen = []
    m.at(ms, lambda l: (l.w8(0x2000056A, 1), seen.append(l.now)))
    m.move(100)
    delay = (m.done_at - seen[0]) / 1000 if seen else -1
    here = m.pos()
    ok, d = physical_ok(m, here, 6)
    check(f"speed {v}: stops, position matches the motor", 100 < here < 1100 and ok and 0 <= delay <= 40,
          f"after {delay:.0f} ms at {here}, {d}")
    check(f"speed {v}: target follows the position, stop flag cleared",
          m.r32(0x2000054C) >> 16 == here and m.r8(0x2000056A) == 0)

# reported position while moving: never far behind the motor
helper = Lens(STOCK)
for v in (55, 919):
    m = lens(MOD, v, start=1100)
    errors = []

    def sample(l, errors=errors):
        here = l.pos()                                   # read before the helper call below
        errors.append(abs(helper.motor_units(l.start, here) - l.phys[0]))

    for k in range(1, 12):
        m.at(k * (1200 if v == 55 else 70), sample)
    m.move(300)
    # the driver model counts a chunk when it starts, the firmware books it when it ends
    check(f"speed {v}: reported position lags by at most one chunk",
          errors and max(errors) <= 80, f"{len(errors)} samples, max {max(errors, default=-1):.0f} motor units")

s = lens(STOCK, start=1100)
errors = []


def sample_stock(l):
    errors.append(abs(helper.motor_units(l.start, l.pos()) - l.phys[0]))


for k in range(1, 8):
    s.at(k * 18, sample_stock)
s.move(300)
print(f"       for comparison, stock reports up to {max(errors):.0f} motor units behind")

print("7) aperture request during a slow focus move")
for dir_target in (300, 1500):
    m = lens(MOD, 175, start=900)
    before = (m.r16(0x20000530), m.r16(0x20000536))
    m.at(500, lambda l: l.w16(0x20000536, 0x800))
    m.move(dir_target)
    ok, d = physical_ok(m, dir_target, 4)
    check(f"-> {dir_target}: aperture moved mid-move", m.phys[1] != 0 and m.r16(0x20000530) == 0x800,
          f"aperture motor {m.phys[1]}, value {before[0]:#x} -> {m.r16(0x20000530):#x}")
    check(f"-> {dir_target}: focus still exact, no stray focus steps", ok and m.pos() == dir_target
          and not m.overlap, f"{d}, overlaps {m.overlap[:2]}")

print("8) many moves in a row on one lens: no accumulating error")


def drift_run(image, mod):
    l = lens(image, 919 if mod else None, start=800)
    rng = random.Random(7)
    dst, stops = 800, 0
    for i in range(300):
        dst = max(-100, min(1600, dst + rng.choice((-1, 1)) * rng.choice((1, 2, 3, 7, 25, 90, 400))))
        if mod:
            v = 0x7FFF if i % 11 == 5 else rng.choice((55, 175, 919, 2194, 3520))
            if abs(dst - l.pos()) > 300 and v < 919:
                v = 919
            speed(v)(l)
            if i % 9 == 4:                                   # new target during the move
                again = max(-100, min(1600, dst + rng.randint(-200, 200)))
                l.at(l.now / 1000 + 30, target(again))
                dst = again
        if i in (100, 200):                                  # stop during a long move
            dst = 100 if l.pos() > 800 else 1500
            speed(919)(l) if mod else None
            l.at(l.now / 1000 + 80, lambda x: x.w8(0x2000056A, 1))
            stops += 1
        l.move(dst)
        l.events.clear()
        dst = l.pos()
    want = helper.motor_units(800, l.pos())
    return l.phys[0] - want, l.pos(), len(l.overlap), stops


stock_drift = drift_run(STOCK, False)
mod_drift = drift_run(MOD, True)
print(f"       stock: {stock_drift[0]:+.0f} motor units after 300 moves (end {stock_drift[1]})")
print(f"       mod:   {mod_drift[0]:+.0f} motor units after 300 moves (end {mod_drift[1]})")
check("drift bounded and no worse than stock",
      abs(mod_drift[0]) <= max(abs(stock_drift[0]), 12) and not mod_drift[2],
      f"stock {stock_drift[0]:+.0f}, mod {mod_drift[0]:+.0f}, overlaps {mod_drift[2]}")

print("9) stack depth (stack is the 1 KiB or so below 0x20000BF8)")
depth = {}
for name, image, v in (("stock", STOCK, None), ("mod", MOD, 175)):
    m = lens(image, v, start=900)
    m.at(500 if v else 50, lambda l: l.w16(0x20000536, 0x800))
    m.move(300)
    depth[name] = 0x20000BF8 - 0x40 - m.min_sp
extra = depth["mod"] - depth["stock"]
check("extra stack below 200 bytes", extra < 200, f"stock {depth['stock']}, mod {depth['mod']} bytes")

print("\nRESULT:", "all checks passed" if not fails else f"{len(fails)} FAILED")
sys.exit(bool(fails))
