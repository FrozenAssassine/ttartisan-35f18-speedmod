#!/usr/bin/env python3
"""Unpack the compressed .data section (Keil scatter-load, routine at 0x08004128).
usage: ramdata.py IMAGE.raw OUT.bin   -> initial RAM contents from 0x20000000
"""
import sys
B = 0x08004000
SRC, SIZE = 0x08018770, 0x4A8

def unpack(img, src=SRC, size=SIZE):
    p = src - B
    out = bytearray()
    def get():
        nonlocal p
        v = img[p]; p += 1
        return v
    while len(out) < size:
        t = get()
        lit = t & 7 or get()
        run = t >> 4 or get()
        for _ in range(lit - 1):
            out.append(get())
        if t & 8:                      # back reference
            back = len(out) - get()
            for i in range(run + 2):
                out.append(out[back + i])
        else:                          # zero fill
            out.extend(bytes(run))
    return bytes(out), p + B

if __name__ == "__main__":
    data, end = unpack(open(sys.argv[1], "rb").read())
    open(sys.argv[2], "wb").write(data)
    print(f"unpacked {len(data):#x} bytes, source ends at {end:#010x}")
