#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sweep_vbf.py - the whole job in one command: your original VBF in, a patched VBF out.

    unpack  ->  apply_gauge_sweep.py  ->  verify_patch.py  ->  pack (with your VBF as template)

Every step is the same tool you could run by hand, and every one of them still refuses on
its own. The output VBF is written only if ALL of them pass, including the full
verify_patch.py check of the patched image against your original. Nothing else is left
behind: the intermediate .bin files live in a temporary folder that is deleted at the end
(use --keep-bin to also get the patched .bin next to the output VBF).

Usage:
  python sweep_vbf.py <original.vbf> <out.vbf> [--keep-bin] [apply_gauge_sweep options]

Any option other than --keep-bin is passed to apply_gauge_sweep.py unchanged (for
example --flag 0x400018BB). The menu variant additionally needs apply_menu_item.py, so it
is not built here - follow the README for that one.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vbf_tool  # noqa: E402

sys.stdout.reconfigure(line_buffering=True)   # keep our lines in order with the child tools


def run(tool, *args):
    print(f"\n=== {tool} " + "=" * max(0, 60 - len(tool)), flush=True)
    r = subprocess.run([sys.executable, os.path.join(HERE, tool), *args])
    return r.returncode == 0


def main():
    args = sys.argv[1:]
    keep = "--keep-bin" in args
    args = [a for a in args if a != "--keep-bin"]
    pos = [a for a in args[:2] if not a.startswith("--")]
    if len(pos) < 2:
        print(__doc__)
        return 1
    src, dst = pos
    opts = args[2:]
    if os.path.abspath(src) == os.path.abspath(dst):
        sys.exit("REFUSED - the output must not overwrite your original VBF")

    v = vbf_tool.Vbf(src)
    errs = v.check()
    print(f"original VBF: {os.path.basename(src)}  part {v.part_number}, "
          f"{len(v.payload)} B at {v.addr:#010x}")
    if errs:
        sys.exit("REFUSED - the original VBF does not pass its own checksums:\n  - "
                 + "\n  - ".join(errs))
    if v.addr != 0x5000:
        sys.exit(f"REFUSED - this VBF loads at {v.addr:#x}; the patch needs the main partition "
                 f"(0x5000), not the graphics one")

    tmp = tempfile.mkdtemp(prefix="sweep_")
    try:
        orig = os.path.join(tmp, "original.bin")
        patched = os.path.join(tmp, "patched.bin")
        with open(orig, "wb") as f:
            f.write(v.payload)
        if not run("apply_gauge_sweep.py", orig, patched, *opts):
            print("\nSTOPPED - the patch refused this image. Nothing was written.")
            return 1
        if not run("verify_patch.py", orig, patched):
            print("\nSTOPPED - verification failed. Nothing was written.")
            return 1
        print("\n=== pack " + "=" * 56)
        if vbf_tool.cmd_pack(src, patched, dst) != 0:
            if os.path.exists(dst):
                os.remove(dst)
            print("\nSTOPPED - packing failed. Nothing was written.")
            return 1
        back = vbf_tool.Vbf(dst)
        if back.check() or back.payload != open(patched, "rb").read():
            os.remove(dst)
            print("\nSTOPPED - the VBF round-trip did not give back the patched image.")
            return 1
        print("round-trip    : OK - the VBF unpacks to exactly the patched image")
        if keep:
            kb = os.path.splitext(dst)[0] + ".bin"
            shutil.copyfile(patched, kb)
            print(f"patched .bin  : {kb}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nDONE - {dst} is ready to flash.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
