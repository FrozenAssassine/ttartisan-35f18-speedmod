#!/usr/bin/env python3
"""Decrypt TTArtisan lens firmware (*.bin) -> raw Cortex-M image.
Format: 0x200 plaintext header, then 0x200-byte blocks = 16-byte marker + 496 bytes
of byte-substituted payload.  usage: decrypt.py IN.bin OUT.raw
"""
import sys
# CHAIN[plain] = cipher byte
CHAIN = bytes.fromhex(
 "bfbebdbcbbbab7b6b5b43938b3b2b1b0" "868e4f4e4c4b4a4948154746449143 40"
 "6f6e6db9b83c3b3a3736353433323130" "7f5f5e2e2c962b2a2928272625242120"
 "afaeadacabaaa9a8a7a6a5a4a3a2a1a0" "cbcad3d24d1f1e1d1a19181712161110"
 "5bf8f75a598c585655542304 03c90100" "dfde2d2f7c9f9e9b9897759493459290"
 "ffef5d5ceeedecfaf9f6f5f4f3f2f1f0" "8f8d8b89885778878584838242418180"
 "ebfefdfcfbeae9e8e7e6e5e4e3e2e1e0" "dd9d9cdcdbdad9d8d7d6d5d41c1bd1d0"
 "8a7e7d7b9a997a79777674957372 7170" "6c3f3e3d6b6a69686766656463626160"
 "0f0e0d0ccf0b090807060522 53525150" "cecdcc0ac8c71413c6c5c402c3c2c1c0")
assert len(CHAIN) == 256 and len(set(CHAIN)) == 256
DEC = bytearray(256)
for plain, c in enumerate(CHAIN):
    DEC[c] = plain

def decrypt(data):
    body = b"".join(data[o + 16:o + 0x200] for o in range(0x200, len(data), 0x200))
    return body.translate(bytes(DEC))

if __name__ == "__main__":
    open(sys.argv[2], "wb").write(decrypt(open(sys.argv[1], "rb").read()))
