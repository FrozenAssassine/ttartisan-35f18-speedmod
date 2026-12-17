# Technical notes: lens mod "speed1"

**Status: works on hardware while recording video (see "HW result"). Live view and stills are unchanged.**

Goal: the focus motor does what the camera asks, on stock camera firmware.

| | Stock lens firmware 1.01 | speed1 |
|---|---|---|
| Camera speed word (code `0x54`) | discarded | selects the motor step period |
| New target during a move | taken over after the move | taken over between chunks (about 20 ms; reversal 9 ms in the test) |
| Wait before a move | 22 ms (sync detection) | none |
| Fast/slow choice | move length, sync pulses, body ID | speed word; short moves (≤ 200 motor steps) still never faster than stock slow |
| Aperture request during a focus move | waits for the move to end | done between two chunks |
| Position reported while moving | up to 510 motor units behind (emulator) | up to 70 motor units behind |

Without a speed word, or with `0x7fff` or 0, the stock routine runs unchanged (identical driver writes and timing in the emulator).

## Build
`python analysis/build_speedmod.py` (clang from Android NDK 27.1.12297006; another compiler gives another hash).
Emulator test: `python analysis/emu_speedmod.py` (needs `unicorn`). Sources: `analysis/speedmod.c`, `analysis/speedmod.ld`.

Patches against stock 1.01: the two focus `motor()` calls of the main loop (`0x0800C8F2`, `0x0800C90C`) call the new routine
at `0x08018980`; the speed word is captured at `0x08006016` (stub at `0x08018EF0`, RAM `0x20000C00`). The image grows by
two 496-byte blocks because the free space behind the data section (464 bytes) is too small.

## Diagnosis: is the mod running?
`mod/TTARTISAN_FX_35F18_II_TEST-crawl.bin` (SHA-256 `6d93ad2cb076bf35ec3764994421cb67157031622e50767bba825f1a979b6748`,
speedmod.c with `-DFORCE_SPEED=150`, emulator-checked) ignores the speed word: every focus move runs at about
150 units/s (full travel about 12 s), in any camera mode. The power-on reference run stays fast. Diagnostic only.

| Result with crawl | Meaning | Next |
|---|---|---|
| Focusing crawls | mod code runs, the bootloader took the longer file; with speed1 the speed word did not arrive as assumed or the test condition did not send a low one | flash speed1, record video with AF-C at -5; if still fast, log the camera's speed word (lenslog card) |
| Focusing as before | the file was not written (or a different file runs) | check the version the USB drive reports; check the flash procedure |

`AF SPEED` is a movie AF-C setting. It says nothing about stills.

## 2026-12-17 HW: speed1 at AF SPEED -5 is still fast
The camera does send the speed word on every drive: old logs (camera-side message logs, TTA at -5) show 55 on the normal
drives (flags `0x10`) and `0x7fff` on the short hold drives (flags `0x110`); at +5 3520. Open: test conditions (recording? movie AF-C?
`aframp` card active, which sends 919 on tiny drives), or the capture hook not seeing the word on real hardware.

**Probe v1 result (2026-12-17, live view, not recording): still very fast** (v1 was `5ad872fc...`: no word 80, word 10x). So either the camera sends `0x7fff`/>=3277 in live view (-> stock path), or the file was not applied. Camera side: speed = `0x168758c`->`0x1685a48`; `0x1687 e6c0` sets speed `0x7fffffff` when `0x1683508()` (`0x164a37c()==1`) is true, else table lookup (`0x164f9ac`/`0x164d86c`, table `0x1ce3a30`, indexed by mode/AF speed). The mode dependence is not decoded.

Probe v2 (SHA-256 `48e0d103aba841b5b92768c8a5f8d7e07d7a7d937bc33e598de245a2b9c02268`) separates: never captured = 40 units/s (about 30 s full travel), word 0/0x7fff = 150 (about 8 s), real word = 10 x word (-5: 550, about 2 s), word >= 3277 = stock. Probe v1 notes:
`mod/TTARTISAN_FX_35F18_II_TEST-probe.bin` (old v1 hash `5ad872fc1136358e06f3ba4cc69a413b1d06e35a64c00a9d6cd8a533d2d26b9c`,
`-DPROBE`) tells these apart by feel: no speed word ever captured = 80 units/s (about 22 s full travel); captured = 10 x the camera value
(-5: 550 units/s, about 3 s); 0x7fff or a value from about 3300 up = stock speed. Emulator: 76 / 525 / 5046 units/s.

## HW result (2026-12-17): speed mod works, only while recording
Test after flashing the probe/speed1 line (exact file of the success report: the probe v2 was the last one flashed; confirm with a
`speed1` run): **in live view (not recording) the focus speed is unchanged (fast); while recording the focus is slower and very
smooth.** Consistent with the camera: outside recording it sends max speed (`0x7fff`/>=3277) or the speed table path is not used, so the
mod falls through to the stock routine by design; while recording it sends the AF-SPEED-dependent word (TTA: 55 at -5 ... 3520 at +5) and the
mod follows it. Not yet checked: all AF SPEED steps, interplay with `aframp`, 12 mm/close-range ends, still-photo AF (expected: unchanged).
Open: confirm `speed1` itself (not only the probe) gives the same result.

## Assumption: unit of the speed word
speed1 reads `0x54` as **camera position units per second**. Evidence: at AF speed +5 the camera sends 3520, and the stock
lens was measured at about 3300 to 3600 units/s on hardware. Not proven. Consequences if it holds:

| AF speed | value | full travel (about 1740 units) |
|---|---|---|
| +5 | 3520 | about 0.5 s |
| +1 | 2194 | about 0.8 s |
| −2 | 175 | about 10 s |
| −5 | 55 | about 30 s |

All lens logs so far were recorded in video. **What the camera sends for stills AF is unknown.** If it sends a middle
value, photo AF gets slower with this mod. The same holds for focus-ring (by wire) moves.

## What the emulator covers
Real firmware routines (dispatcher, main-loop move section, position conversion, aperture path) in Unicorn, plus a model of
the motor driver that latches steps and direction on every VD pulse:
- end position and motor travel exact for long, random, retargeted, reversed and stopped moves
- no VD pulse while a channel is still turning
- no accumulating error over 300 consecutive moves mixed with stock-path moves and two stops (mod +0, stock +2 motor units)
- never faster than the stock cruise setting; at most 64 bytes more stack than stock

## What it does not cover
- Real motor: torque, lost steps, noise. The position is open loop, so lost steps stay until the next power-on.
  speed1 has a pause of at least 0.8 ms between chunks (about 50 per second), longer than stock's chaining. Listen for it.
- Real timing: emulated code takes no time, so rates are optimistic (stock: about 5000 units/s emulated, 3300 to 3600 measured).
- Camera reaction to long slow moves (timeout, lens error).
- The sync-pulse slow mode and the wait for the next sync pulse between chunks are dropped. Their purpose is unknown.
- The bootloader: it is not in the update file.

## Flash order
1. Ask TTArtisan for the installed version (1.0.3, 2025-11-07). It cannot be read back; any flash loses it.
2. Flash `STOCK-padded`. Check mount, AF, aperture. If the lens does not work, flash the original file.
3. Flash `speed1`.

Recovery through the USB bootloader is likely (the app never unlocks flash, never resets itself, has no USB code) but
unproven. A programmer is no sure way back: if the chip is read protected, unlocking erases the bootloader.

## Hardware tests
Camera: **`aframp` / TTA AF RAMP off**, otherwise two layers shape the speed.

| # | Test | Expect |
|---|---|---|
| 1 | Power on, mount, manual focus ring | reference run, no lens error, ring feels as before |
| 2 | Stills AF-S, AF-C, several distances | sharp, not slower than before |
| 3 | Video AF-C, AF speed +5 | like stock |
| 4 | Video AF-C, AF speed 0 and −2 | visibly slower, smooth pulls, no jumps |
| 5 | Video AF-C, AF speed −5, large distance change | slow pull, no lens error |
| 6 | Change aperture during a slow pull | aperture follows, focus stays correct |
| 7 | 20+ minutes of use, then a distant target | no focus drift before power-off |
| 8 | Quiet room, record audio | motor noise compared with stock |
