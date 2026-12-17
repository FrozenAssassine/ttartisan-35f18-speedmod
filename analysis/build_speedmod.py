#!/usr/bin/env python3
"""Build the "speed1" lens mod (speedmod.c): focus moves follow the camera speed word.

Needs clang + ld.lld + llvm-objcopy with an ARM target. Set LLVM_BIN, or the newest
Android NDK under %LOCALAPPDATA%/Android/Sdk/ndk is used.
usage: build_speedmod.py   (reads ../TTARTISAN_FX_35F18_II.bin, writes ../mod/)
"""
import glob
import hashlib
import os
import struct
import subprocess
import tempfile

import build_mod
from build_mod import B, BACK_CAPTURE, HOOK_CAPTURE, ORIG, ORIG_SHA, b_w, encrypt
from decrypt import decrypt

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "mod", "TTARTISAN_FX_35F18_II_MOD-speed1.bin")
CRAWL = os.path.join(HERE, "..", "mod", "TTARTISAN_FX_35F18_II_TEST-crawl.bin")
PROBE = os.path.join(HERE, "..", "mod", "TTARTISAN_FX_35F18_II_TEST-probe.bin")
PADDED = os.path.join(HERE, "..", "mod", "TTARTISAN_FX_35F18_II_STOCK-padded.bin")

CODE = 0x08018980           # erased flash behind the data section (speedmod.ld)
CAPTURE = 0x08018EF0        # speed-word capture stub
EXTRA_BLOCKS = 2            # image is extended by this many 496-byte payload blocks
CALL_SITES = (0x0800C8F2, 0x0800C90C)     # focus motor() calls of the main loop
MOTOR = 0x0800B0AC


def llvm_bin():
    path = os.environ.get("LLVM_BIN")
    if path:
        return path
    found = sorted(glob.glob(os.path.expandvars(
        r"%LOCALAPPDATA%\Android\Sdk\ndk\*\toolchains\llvm\prebuilt\*\bin")))
    assert found, "no LLVM found: set LLVM_BIN"
    return found[-1]


def compile_c(defines=()):
    tool = lambda name: os.path.join(llvm_bin(), name)
    with tempfile.TemporaryDirectory() as tmp:
        obj, elf, raw = (os.path.join(tmp, n) for n in ("s.o", "s.elf", "s.bin"))
        subprocess.run([tool("clang"), "--target=thumbv7m-none-eabi", "-mcpu=cortex-m3",
                        "-mfloat-abi=soft", "-ffreestanding", "-fno-builtin", "-Os",
                        "-Wall", "-Wextra", "-Werror", *defines,
                        "-c", os.path.join(HERE, "speedmod.c"), "-o", obj], check=True)
        subprocess.run([tool("ld.lld"), "--entry=focus_move",
                        "-T", os.path.join(HERE, "speedmod.ld"), obj, "-o", elf], check=True)
        nm = subprocess.run([tool("llvm-nm"), elf], check=True, capture_output=True, text=True).stdout
        subprocess.run([tool("llvm-objcopy"), "-O", "binary", elf, raw], check=True)
        code = open(raw, "rb").read()
    entry = next(int(l.split()[0], 16) for l in nm.splitlines() if l.endswith(" focus_move"))
    assert entry == CODE, f"entry at {entry:#x}"
    return code


def bl(src, dst):
    """Thumb-2 BL: same encoding as B.W with the link bit set."""
    hi, lo = struct.unpack("<HH", b_w(src, dst))
    return struct.pack("<HH", hi, lo | 0x4000)


def capture_stub():
    build_mod.CAVE_CAPTURE = CAPTURE
    assert build_mod.BACK_CAPTURE == BACK_CAPTURE
    return build_mod.cave_capture()


def build(defines=()):
    orig = open(ORIG, "rb").read()
    assert hashlib.sha256(orig).hexdigest() == ORIG_SHA, "unexpected input file"
    img = bytearray(decrypt(orig))
    assert encrypt(orig, img) == orig, "round trip failed"
    img += b"\xff" * (496 * EXTRA_BLOCKS)

    def patch(addr, expect, new):
        o = addr - B
        assert bytes(img[o:o + len(expect)]) == expect, f"unexpected bytes at {addr:#x}"
        img[o:o + len(new)] = new

    code, cap = compile_c(defines), capture_stub()
    assert CODE + len(code) <= CAPTURE, "routine too large"
    assert CAPTURE + len(cap) <= B + len(img)
    patch(CODE, b"\xff" * len(code), code)
    patch(CAPTURE, b"\xff" * len(cap), cap)
    patch(HOOK_CAPTURE, bytes.fromhex("a1494860"), b_w(HOOK_CAPTURE, CAPTURE))
    for site in CALL_SITES:
        patch(site, bl(site, MOTOR), bl(site, CODE))
    return orig, bytes(img), encrypt(orig, img)


if __name__ == "__main__":
    orig, img, mod = build()
    assert decrypt(mod) == img
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "wb").write(mod)
    # same length as the mod, no code change: tests whether the bootloader takes a longer file
    padded = encrypt(orig, decrypt(orig) + b"\xff" * (496 * EXTRA_BLOCKS))
    open(PADDED, "wb").write(padded)
    print("written:", os.path.normpath(PADDED))
    print("sha256:", hashlib.sha256(padded).hexdigest())
    print(f"image {len(decrypt(orig))} -> {len(img)} bytes, file {len(orig)} -> {len(mod)} bytes")
    print("written:", os.path.normpath(OUT))
    print("sha256:", hashlib.sha256(mod).hexdigest())
    crawl = build(("-DFORCE_SPEED=150",))[2]
    open(CRAWL, "wb").write(crawl)
    print("written:", os.path.normpath(CRAWL))
    print("sha256:", hashlib.sha256(crawl).hexdigest())
    probe = build(("-DPROBE",))[2]
    open(PROBE, "wb").write(probe)
    print("written:", os.path.normpath(PROBE))
    print("sha256:", hashlib.sha256(probe).hexdigest())
