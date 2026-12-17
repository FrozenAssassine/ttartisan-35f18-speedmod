# TTArtisan 35mm f/1.8 II (Fuji X): focus speed patch

Source-only research project: a patch for the **TTArtisan 35mm F1.8 II X** lens firmware (v1.01 update file) so the focus motor follows the speed the camera asks for.

**No firmware is included and none will be.** The repo has only the patch source, the build script and notes. You need your own copy of the vendor update file (SHA-256 `eb9304dd74fda91856383d9a02e685dc3d0da2afd02731e1da30fd51ef7dcd2d`, header "SoftwareVersion v1.01").

> Unofficial, not affiliated with TTArtisan or Fujifilm. Flashing a lens can brick it. Recovery through the lens's USB bootloader is likely but unproven. Use at your own risk.

## Problem
Fujifilm bodies send the lens a focus speed with every drive (message code `0x54`; on an X-M5 in video, AF SPEED -5 gives about 55, +5 about 3520). The stock lens firmware discards it and always drives the stepper at full speed (about 3300-3600 camera units/s). In video AF-C this shows up as jerky pulls and overshoot.

## What the patch does
- The two focus `motor()` calls in the main loop (`0x0800C8F2`, `0x0800C90C`) call a new C routine (`analysis/speedmod.c`) that treats the speed word as camera units per second and sets the stepper period accordingly (MS41908-style driver: step period, ramp, chunked moves).
- A small stub hooked into the command dispatcher (`0x08006016`) stores the speed word in unused RAM (`0x20000C00`).
- New targets and stops are taken over between chunks, so the lens can retarget during a move.
- Speed word missing, 0, or `0x7fff` (camera's "max") falls back to the stock routine unchanged.
- The image grows by two 496-byte blocks (the code does not fit in the free flash); the bootloader accepts the longer file.

## Hardware result (Fujifilm X-M5, stock camera firmware)
- **While recording video:** focus follows the camera speed, very smooth.
- **Live view and stills:** unchanged, because the camera sends max speed there.
- Diagnostic builds (`-DFORCE_SPEED=150`, `-DPROBE`) were used to prove that the patched code runs and receives the word.
- Not yet verified: every AF SPEED step, still-photo AF behaviour, long-term use.

## Build
Needs Python 3, an ARM-capable clang with `ld.lld`, `llvm-nm`, `llvm-objcopy` (set `LLVM_BIN`, or Android NDK on Windows), and the original update file placed at the repo root as `TTARTISAN_FX_35F18_II.bin`.

```
python analysis/build_speedmod.py     # writes mod/ (git-ignored)
python analysis/emu_speedmod.py       # Unicorn emulator test, needs `pip install unicorn capstone`
```

The update format is a 0x200-byte plaintext header followed by 0x200-byte blocks of 16-byte marker plus 496 payload bytes with a per-byte substitution (`analysis/decrypt.py`). The build script verifies the input hash and round-trips the container.

## Layout
- `analysis/speedmod.c`, `speedmod.ld`: the patch routine and the firmware symbols it calls
- `analysis/build_speedmod.py`, `build_mod.py`, `decrypt.py`, `ramdata.py`: build tooling, container format, patch points
- `analysis/emu_speedmod.py`: emulator test with a motor-driver model (57+ checks)
- `docs/DETAILS.md`: behaviour table, assumptions (unit of the speed word), emulator coverage and limits, hardware test plan

## Notes for contributors
- Stock firmware: Cortex-M3 (STM32F1-compatible), app at `0x08004000`, bootloader not part of the update file.
- Camera side: speed is produced at `0x168758c` -> `0x1685a48` (X-M5 firmware 1.30); the camera sends max speed outside recording.
- Open: what the camera sends for stills AF, behaviour of other bodies, whether the speed word is exactly camera units/s.
