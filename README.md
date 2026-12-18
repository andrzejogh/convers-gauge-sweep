# convers-gauge-sweep

**Welcome needle sweep for the Ford Convers+ instrument cluster** — the tachometer and
speedometer swing to full scale and back when you switch the ignition on, using the
cluster's **own factory sweep routine**.

Ships with a second, optional tool: a generic way to add your **own on/off item to the
`Advanced` menu**, with the setting stored persistently by the cluster itself.

---

## ✅ Project status — WORKING, IN DAILY USE ON BOTH FIRMWARE VERSIONS

**The patch works.** It has been in daily use for several months, on both supported firmware
versions: first on **14.12** (from August 2026), then on **15.07** (from October 2026, in the
same car after its update to 15.07). Over that time **no problems were observed**: exactly
one sweep per ignition cycle, nothing unexpected while driving, the menu item behaves
correctly. The code this repository generates for 15.07 (two hooks and the code cave) is
byte-for-byte the sweep code that has been running in that car.

It also passes a 20-check emulator suite that runs the cluster's real gauge task (see
[docs/TESTING.md](docs/TESTING.md)), and the one memory-safety question static analysis could
not settle on its own — whether the cluster **bootloader** leaves the 16-byte SRAM window
holding the "sweep already done" marker alone between restarts — has been answered directly:
[@wojtkowiak](https://github.com/wojtkowiak) disassembled a JTAG dump of the bootloader and
confirmed that its stack tops out well below the window and it never writes into it (details
in [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)).

---

## ⚠️ DISCLAIMER — READ BEFORE YOU DO ANYTHING

Reflashing an instrument cluster can **brick it**. A bricked cluster may mean no
speedometer, no warning lights, and a car that is not roadworthy. Recovery may require
JTAG/BDM access or a replacement unit.

- This is an unofficial modification. It is **not** endorsed by Ford.
- **Make a verified backup of your own firmware AND EEPROM before you flash anything.**
  That backup is your only way back.
- Your dump may contain your **VIN and other vehicle data**. Never publish it, and never
  attach it to an issue.
- Check whether modifying instrument cluster software is legal where you drive, and what
  it does to your warranty and insurance.
- **You do this at your own risk.** No warranty of any kind — see [LICENSE](LICENSE).

---

## What it does

The firmware already contains a complete needle-sweep routine — the same one the factory
test menu runs (hold **OK** and switch the ignition on). This patch does not drive the
needles itself. It just **asks for that routine**, once per ignition cycle.

That distinction matters:

- the motion is paced by the **hardware**, and the next stage only starts once the steppers
  report they have arrived, so both needles stay perfectly in sync;
- the patch never takes over the needles — the normal update runs on every single pass,
  exactly as before;
- the entire effect is **setting one bit**. No calibration tables, no arithmetic of our own,
  nothing in the speed path.

**10 bytes** of existing code are modified — two `bl` instructions retargeted, and two
pointer bytes for the menu variant. Everything else is written into space that was empty,
plus one 4-byte word that keeps the cluster's flash self-test passing (see
[Compatibility](#compatibility)).

---

## Two variants — pick the right one

### 1. Default — no menu item (recommended, works on 14.12 and 15.07)

The sweep is always on. Nothing is added to any menu. This is the variant to use unless
you specifically want a switch. The firmware version is recognised from the image itself —
the command is the same for both.

One command, from your original VBF to a VBF ready to flash:

```bash
python tools/sweep_vbf.py original.vbf main_sweep.vbf
```

It unpacks, patches, runs the full `verify_patch.py` check against your original, packs with
your own VBF as the template and confirms the round-trip. The output is written only if every
step passes. The same steps by hand, if you prefer to see each one:

```bash
python tools/vbf_tool.py unpack original.vbf main.bin
python tools/apply_gauge_sweep.py main.bin main_sweep.bin
python tools/verify_patch.py main.bin main_sweep.bin
python tools/vbf_tool.py pack original.vbf main_sweep.bin main_sweep.vbf
```

### 2. With a `Gauge sweep` item in the `Advanced` menu

Adds a switchable **`Gauge sweep`** entry to `Settings → Advanced`. The setting is stored
by the cluster's own menu engine and survives ignition cycles. Switching it back on gives
you an immediate needle test, which is a pleasant way to show it off.

> **⚠️ This variant only applies to 14.12 firmware modified by m0rtal** — the build whose
> `Advanced` menu already contains `Digital speed` and `Engine temp & Voltage`. On stock
> firmware that menu screen does not exist in the form this tool clones.
>
> You do not have to check by hand: the tool **verifies the image and aborts without
> writing anything** if the screen is not there. On stock firmware you will see:
>
> ```
> AssertionError: no screen header @0xdd240 (found 0xefefefef) - this image does not
> have m0rtal's relocated Advanced menu; the menu variant of the patch does not apply here
> ```
>
> If you get that, use variant 1.

```bash
python tools/apply_gauge_sweep.py main.bin tmp.bin --flag 0x400018BB
python tools/apply_menu_item.py tmp.bin main_sweep_menu.bin \
       --label "Gauge sweep" --value-addr 0x400018BB
python tools/vbf_tool.py pack main.vbf main_sweep_menu.bin main_sweep_menu.vbf
```

The two tools are deliberately separate: `apply_menu_item.py` knows nothing about sweeps
and can add an on/off item for **your own** modification just as well.

---

## Compatibility

| | |
|---|---|
| Cluster | Ford **Convers+** (MAC7116, ARM7TDMI-S, Thumb, big-endian) |
| Firmware | **14.12** (`main` partition `CS7T-14C026-CD`) and **15.07** (`CS7T-14C026-CG`), based at `0x5000` |
| In daily use on | Mondeo MK4 FL (facelift) — 14.12 from August 2026, 15.07 from October 2026 |
| Variant 2 additionally | 14.12 firmware modified by **m0rtal** (Advanced menu with Digital speed) |

The version is recognised from the image: its part number **and** every anchor the patch
relies on (both hook sites, the power-state getter, the factory code that accepts the sweep
request) must match one entry of [tools/fw_versions.py](tools/fw_versions.py) exactly. The
addresses for each version were measured on that version's image, never derived by
arithmetic. Anything else is refused before a single byte is written, which makes trying it
on a different build safe: it either matches or it refuses. If it refuses on your dump,
please open an issue with the message — that tells us about a firmware variant we have not
seen.

### Flash self-test (U3000 / "ACC not available")

The cluster continuously adds up its own flash as 32-bit words, and the total must be zero.
Any patch changes that total; if nothing compensates, the cluster logs **DTC U3000** and
reports an internal fault on CAN — on a car with adaptive cruise control you get **"ACC not
available"** a few seconds after start. The patch therefore finishes by setting one word of
empty filler (`0x0F0FFC`) so the image adds up to zero again, and `verify_patch.py` checks
it. Images that already have the test switched off (m0rtal's 14.12 build does) are left
exactly as they were. [convers-bt-audio](https://github.com/andrzejogh/convers-bt-audio)
uses the same word in the same way, so the two patches can be applied in either order.

## Together with BT Audio

[convers-bt-audio](https://github.com/andrzejogh/convers-bt-audio) (track title, artist and
album on the cluster) and this patch use separate code, separate memory and the same flash
self-test word, and each tool re-balances that word from the current state. They can be
applied in **either order** and give the same image:

```bash
python tools/vbf_tool.py unpack original.vbf main.bin
python <convers-bt-audio>/tools/apply_patch_v3.py main.bin step1.bin
python <convers-bt-audio>/tools/apply_render.py step1.bin step2.bin
python tools/apply_gauge_sweep.py step2.bin main_both.bin
python tools/vbf_tool.py pack original.vbf main_both.bin main_both.vbf
```

`verify_patch.py` checks one patch against its input, so for a combined image run it on the
last step (`step2.bin` → `main_both.bin`); the flash self-test line then covers the whole
image.

## Requirements

- **Python 3** — that is all. None of the tools here need third-party packages.
- Your own **`main.bin`** — the `0x5000`-based code partition, unpacked from your VBF
- A way to read and write the cluster (see [docs/FLASHING.md](docs/FLASHING.md))

---

## Repository layout

```
tools/sweep_vbf.py           the whole job in one command: original VBF in, patched VBF out
tools/apply_gauge_sweep.py   the patch itself (two code veneers, one code cave)
tools/fw_versions.py         supported firmware versions, their addresses, flash self-test
tools/apply_menu_item.py     add your own on/off item to the Advanced menu
tools/vbf_tool.py            VBF <-> BIN, with checksums; refuses a template of another part
tools/verify_patch.py        check a patched image before you flash it (--disasm: listing)
docs/HOW_IT_WORKS.md         what is changed, byte by byte, and why
docs/FLASHING.md             reading, patching and writing back
docs/TESTING.md              verify on your own dump before touching the car
```

**No firmware images are included and none may be committed** — see
[.gitignore](.gitignore). Every user patches their own dump.

---

## Limitations and known behaviour

- **The sweep runs once per ignition cycle**, on the first start that reaches normal
  operation. The cluster restarts several times in a row at ignition-on; that is a property
  of the cluster, not of this patch, and the patch is built around it.
- **After a very short cycle** — ignition on and straight back off — the next start may not
  sweep. Ending a cycle is detected either from a long enough run followed by a short power
  outage, or from a long outage on its own; a very brief cycle can satisfy neither in time.
  It corrects itself on the following cycle.
- **The analog and digital speed readouts do not show the same number**, and never did.
  They come from two different variables and two different processing chains — the needle
  goes through the factory calibration table (which by law reads high), the digital value
  does not. This patch touches neither of them.
- **Variant 2 needs m0rtal's 14.12 firmware**, as described above. On 15.07 use variant 1.

---

## Contributing

Bug reports and dumps that the tools refuse are welcome — open an
[issue](../../issues). Please **never attach a firmware dump**; it
contains your VIN.

If you have a cluster on the bench, a CAN capture, or a different firmware build, that is
exactly the kind of help this project needs.

## Acknowledgements

- **[@wojtkowiak](https://github.com/wojtkowiak)** — disassembled a JTAG dump of the cluster
  bootloader (PBL) and confirmed, statically and dynamically, that it never touches the
  16-byte SRAM window this patch uses for its persistent marker. That independently settled
  the one memory-safety question the earlier evidence could only infer. Thanks!

## License

MIT — see [LICENSE](LICENSE).
