# How it works

The short version: the firmware already knows how to sweep the needles. This patch asks it
to, once per ignition cycle, and spends most of its code deciding when "once per ignition
cycle" has come around again.

Addresses in sections 1–6 are those of **14.12**, where the design was developed. The patch
supports **15.07** as well; section 7 lists what is different there, and how both versions
are kept passing the cluster's flash self-test.

---

## 1. The sweep is not ours

Hold **OK** and switch the ignition on, and the cluster runs a gauge test: both needles to
full scale and back. That routine is in the firmware already, and it is good — the pace
comes from the stepper hardware, and each stage waits until both needles report they have
arrived, so they stay in sync.

Rather than driving the needles ourselves (an early version did, and they visibly
wandered), the patch just raises the request that starts it:

```
request   set bit 7 of *(u8*)0x400075EA           (gauge module flags)
accepted  FUN_0x353DE @0x3540E - if the power state from FUN_0x22C32 is 2 or 3
          and the module state (*(u8*)0x400075E8) is 9, flags are rewritten to 0x70
executed  FUN_0x34F6E - stages zero -> full scale -> zero, each advancing only after
          FUN_0x34B38 confirms the steppers arrived
```

The stages use the **same setter functions and the same calibration table** as normal
operation (`FUN_0x34D04`, `FUN_0x34D18`, `FUN_0x343A8`). "Full scale" is the calibrated end
of the printed scale, not an overdrive into the mechanical stop. Nothing about the needles'
calibration can be changed by a sweep — the four zero-offset fields at `0x400075F2..F8`
have no references anywhere in the image.

---

## 2. The hard part: the cluster restarts several times per ignition

This is the fact the whole design is built around, and it took a while to establish.

At ignition-on, the firmware does not start once. It **restarts four or five times in a
row**, and each restart re-runs the C runtime startup. That startup, at ARM code
`0x5348..0x5410`, gives the SRAM map:

| range | what | what startup does to it |
|---|---|---|
| `0x40000000..0x40000810` | noinit | **nothing** |
| `0x40000810..0x4000190C` | `.data` | reloaded from ROM at `0xD630C` |
| `0x4000190C..0x4000B008` | `.bss` | **zeroed** |
| `0x4000B008..0x4000B7F0` | heap | filled `0xEFEFEFEF`, and verified afterwards |
| `0x4000B7F0` | lower stack canary | `0x5A`, checked at `0x1E5EE` |
| `0x4000B7F4..0x4000BFEC` | stack | filled `0xEFEFEFEF` |
| `0x4000BFEC` | upper stack canary = initial SP | `0x5A`, checked at `0x1E5E6` |
| `0x4000BFF0..0x4000BFFF` | noinit, **unreferenced anywhere in the image** | **nothing** |

So a "sweep already done" flag kept in `.bss` is wiped on every restart, and the sweep runs
once per restart. That is exactly what several early versions did.

### Where the state lives instead

```
0x4000BFF4 (u32)   bits 31..16  header 0x5B39  - is this content ours, or RAM garbage?
                   bit  15      a sweep already ran in this ignition cycle
                   bits 14..0   counter of WORKING passes, saturating at ONRUN

0x4000BFF8 (u32)   counter of consecutive UNUSUAL passes - menu item off, or cluster
                   powered down; reset on every normal working pass
```

**Zero bytes of `.bss` are used.** That is not stylistic. An empirical write map of the
whole image — built by firing every one of the 3820 functions at an emulator and recording
every SRAM write — found **no contiguous 16-byte area in `.bss` that nothing writes to**.
An earlier version kept a byte at `0x40009331`, which turned out to sit at offset `+0x52`
inside a **500-byte text buffer at `0x400092DE`**
(`FUN_0x576AA` clears it, among other times, when you change the radio station). The
symptom on the road was a sweep roughly once a minute.

Why `0x4000BFF4` is trusted, in decreasing order of strength:

1. The startup code, read directly, does not touch it, and the stack grows **down** from
   `0x4000BFEC`.
2. Field evidence: an earlier build kept its marker there and produced **exactly one sweep**
   at ignition, repeatedly. For that, the word had to survive the whole restart burst —
   including whatever the bootloader does between restarts.
3. No literal anywhere in the image falls in `0x4000BFF0..0x4000BFFF`. The single
   occurrence of `0x4000BFFF` is a **bound constant** in the address validator at `0x43F74`.
4. No computed address can reach it either: the upper SRAM contains exactly four bases
   (`0x4000B008`, `0x4000B7F0`, `0x4000BFEC`, `0x4000BFFF`), none used with a register index
   or an offset that reaches our words.
5. The firmware's pattern guard (`FUN_0x150DA`, two callers) covers `0x4000B008..0x4000B7F0`
   and only **reads**, so our writes cannot trip its error path.

6. **The bootloader, checked directly.** Point 1 only covers the application startup, not the
   bootloader (PBL) at `0x0..0x5000`, which is in no VBF dump — so for a long time only the
   field evidence in point 2 spoke to it. That gap is now closed.
   [@wojtkowiak](https://github.com/wojtkowiak) disassembled a JTAG dump of the PBL and checked
   it both ways. Its reset prologue loads the stack top from a literal `0x4000BEFC`, and all
   three `SP` writes in the entire 20 480-byte PBL derive from it and grow **down** — so the
   highest address the PBL stack can reach is `0x4000BEFC`, **244 bytes below** our window.
   Statically, no PBL literal falls in `0x4000BFF0..0x4000BFFF` (the highest of its 62 SRAM
   literals is `0x4000BEFC`); dynamically, a full boot from `0x0` through the application
   (40 M instructions) recorded **381 240** writes into the PBL's own stack window and
   **zero** into ours.

The bootloader question is therefore settled by point 6 rather than inferred from point 2.

*Caveat: the PBL analysed above was dumped from a donor cluster whose native firmware is 1507;
the PBL is believed unchanged across the 1412–1507 range. It is treated here as strong
independent confirmation, not absolute proof — thanks to [@wojtkowiak](https://github.com/wojtkowiak)
for running it.*

---

## 3. Two hooks, and why they are not equivalent

Both hooks replace an existing `bl` and always call the original, so the firmware's own flow
is unchanged apart from a few cycles.

| hook | replaces | runs when | what our veneer does |
|---|---|---|---|
| `0x34FCA` | `bl 0x34EC8` | cluster **powered**, module state 9, no sweep in progress | raises the request, keeps the working counter |
| `0x35682` | `bl 0x3536A` | module state **22**, i.e. cluster **off** | the only code that clears the marker |

That asymmetry is the core of the design. The clearing path lives in a dispatcher case that
**is not executed at all while the cluster is powered**. So no memory corruption, however it
arises, can produce a sweep while you are driving — that is a property of the control flow,
not of a well-chosen address.

An earlier version had a second clearing path inside the *powered* hook. That is precisely
the one that turned a stray `memset` into needles sweeping at 90 km/h.

---

## 4. Deciding that an ignition cycle has ended

The cluster-off hook needs the power state (`*(u8*)0x40006B31`, what `FUN_0x22C32` returns)
to be neither 2 nor 3 for a number of consecutive passes. Which threshold applies depends on
how much the cycle worked:

| working passes | unpowered passes required | why |
|---|---|---|
| ≥ `ONRUN` (3000, ~60 s) | `CLEAR_TICKS` (150, ~3 s) | this was a drive; a few seconds unpowered is proof enough |
| < `ONRUN` | `CLEAR_LONG` (3000, ~60 s) | the long outage is proof by itself — a restart from the start-up burst ends within seconds and cannot sit unpowered that long |

In the second case the working counter is also **reset**, so consecutive restarts from the
burst cannot add up to the threshold between them.

If the cluster loses power at key-off before the veneer counts `CLEAR_TICKS`, the working
counter is still saturated — so the clearing simply completes during the start-up phase of
the next cycle, and the sweep happens normally.

### Everything is counted in task passes, never in seconds

The gauge task runs about **50 times per second** — measured on the car, not assumed. The
unit of the firmware's own time base (`*(u16*)0x40006672`) has never been verified, and
three earlier versions failed precisely because thresholds were expressed in seconds and
converted through that assumption. Nothing in the current design depends on it.

The `--uptime-s` option exists **only** to measure that unit: build with `--uptime-s 20` and
time with a stopwatch how long it really takes before the needles move.

---

## 5. What is actually written to the image

**10 bytes** of existing code change. Everything else goes into space that was empty.

```
0x034FCA   4 B   bl 0x34EC8  ->  bl <cave>          (retargeted, still a bl)
0x035682   4 B   bl 0x3536A  ->  bl <cave>
0x09B8AC 188 B   code cave, was 448 bytes of zeros  (224 B in the menu variant)
```

The menu variant adds:

```
0x04B39A   1 B   screen table pointer byte
0x04C072   1 B   screen table pointer byte
0x0DDD00 592 B   cloned menu descriptor, was 0xEF filler
```

### Memory accessed at runtime

The gauge task runs ~50 Hz and exactly **one** of the two veneers runs on each pass.

Powered branch: reads the state word and the menu byte, writes the state word, and — on
the single pass that issues the request — read-modify-writes `0x400075EA`.

Cluster-off branch: reads the power state; only if it is not 2 or 3 does it read and write
the two state words.

That is the complete list. The patch reads and writes **four addresses** in total, plus a
few bytes of stack.

---

## 6. The menu item

`apply_menu_item.py` is independent of the sweep and can carry any on/off setting.

On this cluster the live `Advanced` screen is **not** the factory descriptor at `0x08A9C8`
— that one is dead. m0rtal's build relocated the screen to `0x0DD224` and hooked it up with
two pointers in the screen tables. The tool does the same thing once more: clones the live
descriptor into free `0xEF` space, relocates its internal pointers, appends one `0x48`-byte
record of type `0x37` (on/off) pointing at a setting byte in RAM, bumps the item count, and
repoints those same two table entries. Nothing is moved in place, and the old descriptor is
left intact but orphaned.

The setting byte is written and persisted by the cluster's **own** menu engine, including
storage in EEPROM. The patch only reads it.

On firmware without that relocated screen the header check fails and the tool aborts
without writing anything — which is why the menu variant cannot damage a stock image.

---

## 7. Firmware 15.07, and the flash self-test

### Same design, measured addresses

The 15.07 support is the same design, instruction for instruction — only the addresses differ.
Each 14.12 function was found in 15.07 by a **masked signature of its body** (every `bl` and
every pc-relative literal offset wildcarded, everything else exact), with exactly one hit
each. The gauge module code moved by −0x3D8, its SRAM struct by +0x10.

| | 14.12 (`CS7T-14C026-CD`) | 15.07 (`CS7T-14C026-CG`) |
|---|---|---|
| power-ON branch call (hook 1) | `0x34FCA` `bl 0x34EC8` | `0x34BF2` `bl 0x34AF0` |
| state-22 dispatcher call (hook 2) | `0x35682` `bl 0x3536A` | `0x352AA` `bl 0x34F92` |
| task that accepts the request | `0x353DE` | `0x35006` |
| gauge module flags (bit 7 = request) | `0x400075EA` | `0x400075FA` |
| power state (2/3 = on) | `0x40006B31`, getter `0x22C32` | `0x40006B45`, getter `0x22CD6` |
| code cave | `0x9B8AC` (zeros) | `0xF5000` (`0xEF` linker filler) |
| state words | `0x4000BFF4` / `0x4000BFF8` | `0x4000BFF4` / `0x4000BFF8` (unchanged) |

[tools/fw_versions.py](../tools/fw_versions.py) holds this table. Before writing anything, the
patch checks on the image that both hooks hold the expected `bl`, that the power getter really
reads the power-state byte, and that the task really is the factory "bit 7 + state 9 → `0x70`"
code addressing the expected flags byte.

The startup code (ARM `0x5348..0x5410`) is the same as in 14.12 apart from the section bounds
(`.data` up to `0x40001914`, `.bss` up to `0x4000B038`). The stack still tops out at
`0x4000BFEC`, and `0x4000BFF0..0x4000BFFE` has no reference anywhere in the 15.07 image either,
so the state words stay where the car proved them.

On a car this code has been in daily use on 15.07 since October 2026 — the code this
repository generates is byte-for-byte the code in that car — with no problems observed. The
emulator shows the whole chain on 15.07 as on 14.12: the cave sets `0x80`, the factory task
accepts it (`0x70`), the three factory stages follow (`0x60` → `0x40` → `0x00`), exactly one
request, and the state-22 hook executes zero times while powered.

### The flash self-test

The firmware checks its own flash in the background: 32 blocks of `0x8000` bytes
(`0x000000..0x0FFFFF`), one block per pass of a periodic task (`0x424B8` on 14.12, `0x42230`
on 15.07), added up as 32-bit big-endian words. The total must be **0**, and the factory
application image adds up to exactly 0.

Any patch changes that total. If nothing compensates, the test fails, the cluster stores
**DTC U3000** and sets an internal-fault bit in CAN frame `0x230` — on a car with adaptive
cruise control that shows up as **"ACC not available"** a few seconds after start.

So the last step of `apply_gauge_sweep.py` is to set one word of empty `0xEF` linker filler,
at `0x0F0FFC` in both versions, to whatever makes the image add up to 0 again. Images that
have the test switched off — the `bne` in its "done?" routine replaced by a `nop`, as in
m0rtal's 14.12 build — are recognised and left untouched, so the 14.12 output on that build is
byte-identical to what earlier releases produced. `verify_patch.py` recomputes the sum on the
patched image and refuses it if it is not 0.

[convers-bt-audio](https://github.com/andrzejogh/convers-bt-audio) uses the same word and the
same rule (re-balance from the current state), so the two patches can be applied in either
order and give the same image.
