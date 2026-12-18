#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fw_versions.py - the ONE table of cluster firmware versions the gauge sweep supports, the
fingerprint that decides which one (if any) an image is, and the flash self-test balancing.

apply_gauge_sweep.py and verify_patch.py both import this module, so an address exists in
exactly one place.

Rules this table follows
------------------------
* Every address was MEASURED on that version's image, never derived by arithmetic. On 15.07 each
  14.12 function was found by a masked signature of its body (every `bl` and every pc-relative
  literal offset wildcarded, everything else exact) - exactly one hit each. The gauge module
  moved by -0x3D8 in code and its SRAM struct by +0x10.
* An image is accepted only if it carries the version's part number AND every anchor matches:
  both hook sites hold the expected `bl`, the power getter really reads the power-state byte, and
  the task that takes the request really is the factory "bit 7 + state 9 -> 0x70" code reading
  the expected flags byte. Anything else is refused before a single byte is written.

Flash self-test
---------------
The firmware checks its own flash in the background: 32 blocks of 0x8000 B (0x000000..0x0FFFFF)
added up as 32-bit big-endian words; the total must be 0. The factory application image adds up
to exactly 0. Any patch changes the total, the test fails, the cluster stores DTC U3000 and flags
an internal fault on CAN - on a car with adaptive cruise control: "ACC not available" a few
seconds after start. So the last step of the patch is balance(): one word of 0xEF linker fill
(SUM_WORD) is set so that the image adds up to 0 again. Some modified images (m0rtal's 14.12
build among them) have the test switched off instead - the `bne` in "done?" replaced by a nop;
those are left as they are. SUM_WORD is the same word convers-bt-audio uses, and both tools
re-balance from the current state, so they can be applied in either order.
"""
import struct

BASE = 0x5000             # the application partition is mapped at 0x5000 (mem = file offset + BASE)
IMAGE_SIZE = 0xFB000      # 1 028 096 B - the application block of a Convers+ FL VBF

# Flash self-test: start / done? / one block / verdict - 90 B, byte-identical in every supported
# version, checked AT SUM_START. Bytes 0x12..0x13 are the `bne` of "done?": stock d1 01, or 46 c0
# (nop) in images that have the test switched off.
SUM_SIG = bytes.fromhex(
    "494120006008202060484770483e68402800d1012001477020004770b4304d3a686a1e5403e0210103c9184321"
    "002a00d009e0026802185130044298d3fa682818406028606cbc304770482f68002800d1012001477020004770")
SUM_BNE = (0x12, bytes.fromhex("d101"), bytes.fromhex("46c0"))
SUM_FILL = b"\xEF\xEF\xEF\xEF"

# The factory task that takes the request: "flags bit 7 set and module state 9 -> flags = 0x70",
# at task + 0x30. Identical in both versions.
TASK_ACCEPT = bytes.fromhex("79200600d50678a02809d10220707120")

VERSIONS = {
    "14.12": dict(
        part="CS7T-14C026-CD",
        HOOK_TICK=0x34FCA, ORIG_TICK=0x34EC8,  # FUN_0x34F6E, the "power ON" branch
        HOOK_OFF=0x35682, ORIG_OFF=0x3536A,    # dispatcher case for module state 22 (cluster off)
        GST_FLAGS=0x400075EA,                  # gauge module struct 0x400075E6 + 4; bit 7 = request
        PWR_STATE=0x40006B31,                  # power state; 2/3 = on
        POWER_GETTER=0x22C32,                  # ldr r0,=0x40006B2F ; ldrb r0,[r0,#2] ; bx lr
        TASK=0x353DE,                          # takes the request (state 9 -> flags 0x70)
        CAVE=0x9B8AC, CAVE_FILL=0x00,          # 448 zero bytes (the car-proven placement)
        SUM_START=0x218F0,
        SUM_WORD=0xF0FFC,                      # inside the 0xEF linker fill 0xD7430..0xFFFF8
        MENU=True,                             # apply_menu_item.py knows m0rtal's 14.12 menu
    ),
    "15.07": dict(
        part="CS7T-14C026-CG",
        HOOK_TICK=0x34BF2, ORIG_TICK=0x34AF0,
        HOOK_OFF=0x352AA, ORIG_OFF=0x34F92,
        GST_FLAGS=0x400075FA,                  # struct 0x400075F6 (+0x10) + 4
        PWR_STATE=0x40006B45,                  # getter reads [0x40006B43, #2]
        POWER_GETTER=0x22CD6,
        TASK=0x35006,
        CAVE=0xF5000, CAVE_FILL=0xEF,          # inside the 0xEF linker fill 0xD7D78..0xFFFF8
        SUM_START=0x21994,
        SUM_WORD=0xF0FFC,
        MENU=False,
    ),
}


class Refused(Exception):
    """The image is not one this patch can be applied to. Nothing was written."""


# ---------------------------------------------------------------------------------------------
def ebl(src, dst):
    """Thumb-1 BL from src to dst (big-endian halfword pair), +-4 MB range."""
    o = (dst - (src + 4)) & 0x1FFFFFF
    S = (o >> 24) & 1; i1 = (o >> 23) & 1; i2 = (o >> 22) & 1
    im10 = (o >> 12) & 0x3FF; im11 = (o >> 1) & 0x7FF
    j1 = (~(i1 ^ S)) & 1; j2 = (~(i2 ^ S)) & 1
    return struct.pack('>HH', 0xF000 | (S << 10) | im10, 0xD000 | (j1 << 13) | (j2 << 11) | im11)


def bl_target(d, va):
    """Decode a Thumb-1 BL pair exactly as the CPU does (None if it is not a BL)."""
    h1, h2 = struct.unpack(">HH", bytes(d[va - BASE:va - BASE + 4]))
    if (h1 & 0xF800) != 0xF000 or (h2 & 0xF800) != 0xF800:
        return None
    off = ((h1 & 0x7FF) << 12) | ((h2 & 0x7FF) << 1)
    if off & 0x400000:
        off -= 0x800000
    return va + 4 + off


def at(d, addr, n):
    return bytes(d[addr - BASE:addr - BASE + n])


def _lit(d, ldr_va):
    """Value loaded by a Thumb `ldr rX,[pc,#imm]` at ldr_va."""
    h = struct.unpack(">H", at(d, ldr_va, 2))[0]
    return h, struct.unpack(">I", at(d, ((ldr_va + 4) & ~3) + (h & 0xFF) * 4, 4))[0]


def _anchors(d, c, patched_ok):
    """List of (name, ok, detail) for every anchor of version c.

    patched_ok: also accept the hook sites when they already point at this version's cave
    (used by verify_patch.py on the patched image)."""
    out = []
    for name, hook, orig in (("power-ON call", c["HOOK_TICK"], c["ORIG_TICK"]),
                             ("state-22 call", c["HOOK_OFF"], c["ORIG_OFF"])):
        t = bl_target(d, hook)
        ok = t == orig or (patched_ok and t is not None and c["CAVE"] <= t < c["CAVE"] + 0x200)
        det = f"bl {t:#x}" if t is not None else "not a bl"
        if not ok and t is not None and c["CAVE"] <= t < c["CAVE"] + 0x200:
            det += " = this patch's cave: the image is ALREADY PATCHED, start from your original"
        out.append((f"{name} @{hook:#x}", ok, det))
    g = c["POWER_GETTER"]
    h, base = _lit(d, g)
    ok = h & 0xF800 == 0x4800 and at(d, g + 2, 4) == bytes.fromhex("78804770") \
        and base + 2 == c["PWR_STATE"]
    out.append((f"power getter @{g:#x}", ok, f"reads {base + 2:#x}"))
    t = c["TASK"]
    h, lit4 = _lit(d, t + 4)
    ok = (h & 0xFF00 == 0x4C00 and at(d, t + 8, 2) == bytes.fromhex("3c2c")
          and lit4 - 0x2C + 4 == c["GST_FLAGS"]
          and bl_target(d, t + 0x1E) == g
          and at(d, t + 0x30, len(TASK_ACCEPT)) == TASK_ACCEPT)
    out.append((f"gauge task @{t:#x}", ok, f"flags {lit4 - 0x2C + 4:#x}"))
    return out


def detect(d, patched_ok=False):
    """-> (version, config). Raises Refused with the reason when no version matches fully."""
    if len(d) != IMAGE_SIZE:
        raise Refused(f"image is {len(d)} bytes, expected {IMAGE_SIZE} - is this the 0x5000-based "
                      f"main partition unpacked from the VBF?")
    reasons = []
    for v, c in VERSIONS.items():
        if c["part"].encode() not in bytes(d):
            reasons.append(f"{v}: part number {c['part']} not in the image")
            continue
        bad = [f"{n} ({det})" for n, ok, det in _anchors(d, c, patched_ok) if not ok]
        if bad:
            reasons.append(f"{v}: part number matches, but these anchors do not: " + ", ".join(bad))
            continue
        return v, dict(c, version=v)
    raise Refused("no supported firmware version matches this image:\n  " + "\n  ".join(reasons))


# ---------------------------------------------------------------------------------------------
def rom_sum(d):
    """What the firmware's flash self-test adds up over the application image (must be 0)."""
    n = len(d) // 4
    return sum(struct.unpack(f">{n}I", bytes(d[:n * 4]))) & 0xFFFFFFFF


def selftest_state(d, c):
    """'on' (stock), 'off' (the test is switched off in this image) or None (not recognised)."""
    got = at(d, c["SUM_START"], len(SUM_SIG))
    o, on, off = SUM_BNE
    if got[:o] != SUM_SIG[:o] or got[o + 2:] != SUM_SIG[o + 2:]:
        return None
    return "on" if got[o:o + 2] == on else "off" if got[o:o + 2] == off else None


def sum_ok(d, c):
    """(ok, text): would this image pass the firmware's flash self-test?"""
    st = selftest_state(d, c)
    if st == "off":
        return True, "flash self-test is switched off in this image"
    if st is None:
        return False, "flash self-test routine not recognised"
    s = rom_sum(d)
    return s == 0, ("flash self-test sum is 0" if s == 0 else
                    f"flash self-test sum is {s:#010x}, must be 0 - the car would log U3000 "
                    f"and report 'ACC not available'")


def balance(before, after, c, log=print):
    """Last step of the patch: make `after` add up to 0 again, as `before` did.

    Only the 4 bytes at SUM_WORD are ever written. Raises Refused when that cannot be done
    safely."""
    st = selftest_state(after, c)
    if st is None:
        raise Refused(f"the flash self-test routine @{c['SUM_START']:#x} is not the expected one")
    if st == "off":
        log("flash self-test: switched off in this image - no balancing needed")
        return bytearray(after)
    if rom_sum(after) == 0:
        log("flash self-test: image adds up to 0 - OK")
        return bytearray(after)
    o = c["SUM_WORD"] - BASE
    cur = bytes(after[o:o + 4])
    if rom_sum(before) != 0 and cur != SUM_FILL:
        raise Refused(f"the input image does not add up to 0 and the balancing word "
                      f"@{c['SUM_WORD']:#x} is in use ({cur.hex(' ')})")
    word = (struct.unpack(">I", cur)[0] - rom_sum(after)) & 0xFFFFFFFF
    out = bytearray(after)
    out[o:o + 4] = struct.pack(">I", word)
    assert rom_sum(out) == 0
    if rom_sum(before) != 0:
        log("flash self-test: the INPUT image did not add up to 0 (patched with an older tool?)")
    log(f"flash self-test: balancing word {word:#010x} @{c['SUM_WORD']:#x} - image adds up to 0")
    return out
