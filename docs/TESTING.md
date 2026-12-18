# Testing — before you touch the car

> The patch has been in daily use for months on 14.12 and 15.07. Checking your own dump
> first still costs nothing and catches a wrong file before it reaches the car.

Everything on this page runs on your desk, against **your own dump**. No car, no CAN
adapter, no risk.

---

## 1. The patch tools verify the image themselves

You do not have to check compatibility by hand. Both tools read the exact bytes at every
site they touch and **abort without writing** if anything differs:

- the firmware version is recognised from the part number **and** every anchor (both hook
  sites, the power-state getter, the factory code that accepts the request) — an image that
  matches neither 14.12 nor 15.07 completely is refused, and so is an image that is already
  patched;
- every hook site must contain the expected `bl` instruction;
- the code cave must be free (zeros on 14.12, `0xEF` filler on 15.07);
- the flash self-test must still pass afterwards — the tool balances it (see
  [HOW_IT_WORKS.md §7](HOW_IT_WORKS.md#7-firmware-1507-and-the-flash-self-test));
- for the menu variant, the `Advanced` screen header must be present, the item count must
  be self-consistent, the first record must be the expected type, the screen tables must
  point where expected, and the destination must be free `0xEF` filler.

So the honest test of "does this apply to my firmware?" is simply to run it. If it prints
`OK` on every line, it matched. If it raises an `AssertionError`, it did not — and nothing
was written.

A stock image without m0rtal's menu gives exactly this, which is the intended outcome:

```
AssertionError: no screen header @0xdd240 (found 0xefefefef) - this image does not have
m0rtal's relocated Advanced menu; the menu variant of the patch does not apply here
```

## 2. Verify the result before flashing

`verify_patch.py` compares your original with the patched file and answers one question:
**did anything change outside the regions it is supposed to?**

```bash
python tools/verify_patch.py main.bin main_sweep.bin
```

It detects the firmware version and which variant you built, lists the changed regions,
re-derives both branch targets the way the CPU will and confirms they now point into the
code cave, checks that the space used was genuinely empty beforehand, and recomputes the
flash self-test sum. Example on stock 15.07:

```
firmware: 15.07 (CS7T-14C026-CG)

variant detected: 1 (default, no menu item)

changed regions
  file 0x02FBF2..0x02FBF5  (VA 0x034BF2)  4 bytes
  file 0x0302AA..0x0302AD  (VA 0x0352AA)  3 bytes
  file 0x0EBFFC..0x0EBFFF  (VA 0x0F0FFC)  4 bytes
  file 0x0F0000..0x0F00BB  (VA 0x0F5000)  188 bytes
  OK   199 changed bytes, all inside the expected regions

hooks
  OK   power-on : original called 0x34af0 as expected
  OK   power-on : now calls the code cave at 0xf5000
  OK   cluster-off: original called 0x34f92 as expected
  OK   cluster-off: now calls the code cave at 0xf5050

code cave
  OK   the 188 bytes used were all 0xef filler in the original

flash self-test
  OK   flash self-test sum is 0

ALL CHECKS PASSED - image looks sane.
```

With `--disasm` (needs `pip install capstone`) it also prints what the CPU will execute: both
hook sites and the whole code cave as Thumb instructions, followed by the literal pool — the
state-word addresses, the `0x5B39` header, the thresholds, and this version's flags and
power-state addresses. A quick way to read the patch with your own eyes.

Any line that says `UNEXPECTED` or `DO NOT FLASH` means stop. The check has teeth — flip a
single byte anywhere else in the file and it fails (twice: as an unexpected region and as a
broken flash self-test sum).

## 3. Verify the VBF round-trip

Packing recomputes checksums. Confirm the container gives back exactly what you put in:

```bash
python tools/vbf_tool.py pack original.vbf main_sweep.bin main_sweep.vbf
python tools/vbf_tool.py unpack main_sweep.vbf roundtrip.bin
cmp main_sweep.bin roundtrip.bin && echo "round-trip OK"
```

`pack` also validates the container itself and should print `validation: OK`, and it refuses
a template whose part number is not the one inside the image. `sweep_vbf.py` does this
round-trip check by itself.

---

## What is tested beyond this

The patch is developed against an emulator harness that loads the firmware into a Unicorn
ARM core and runs **the cluster's real gauge task** (`FUN_0x353DE`) pass by pass, reading
back the actual module registers. The suite currently has 20 checks, including (addresses
as on 14.12; the 15.07 port was run through the same harness — see
[HOW_IT_WORKS.md §7](HOW_IT_WORKS.md#7-firmware-1507-and-the-flash-self-test)):

| check | what it does |
|---|---|
| factory sweep | bit 7 of `0x400075EA` really drives the stock routine: request → `0x70` → zero → full scale → zero → flags cleared |
| hardware pacing | with the steppers reporting "still moving", the sequence stalls; it advances only once they report arrival |
| survives restarts | five simulated firmware restarts (`.data` from ROM, `.bss` zeroed, time base reset) → **exactly one** request |
| start-up phase | a fresh start with a small working counter must **not** clear the marker; with a saturated one it must |
| text buffer | 1800 passes while the `0x400092DE` buffer is cleared and rewritten over and over → **one** request, and the patch writes nothing into that buffer |
| driving | 10 000 passes with the time base jumping over its whole range → **one** request, and the clearing hook executes **zero** times |
| short cycle | a short run must not be cleared by the short threshold, but must be by the long one |
| image diff | the patched image differs from stock only in the two hooks, the cave and the flash balancing word |

That harness is part of the development tree rather than this repository, because it also
needs a firmware image to run against and several tools that are not specific to this
patch. **If you want to run it, open an issue and say so** — it is straightforward to
publish, and knowing somebody would use it is a good reason to do the work.

---

## Reporting

Useful reports say what you saw, in this order:

1. vehicle, firmware version and part number (the first line of the patch output), and
   which variant you built;
2. what happened at the **first** ignition after flashing;
3. what happened at the **next few** ignition cycles;
4. anything at all while driving.

Please **never attach a firmware dump** — it contains your VIN. The output of the patch
tools and of `verify_patch.py` is safe to paste and is usually enough.
