"""Repair unsupported TBL/TBU reads emitted by the pinned PPU lifter.

The exact no-op comment retains the original destination and SPR operand.
Only replace these complete comments, never unrelated instructions, headers,
game ELF bytes or the upstream checkout. A fresh lift and an existing
verified lift use the same transformation. Keep untouched files' timestamps.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

PROFILE = "hs-mfspr-timebase-v1"
PIN = "41b49d95b95c19cf72adca9bced59bc247fe5518"

# ppu_lifter.py _translate_op emits:
# /* mfspr <insn.operands>: unsupported SPR -- no-op */;
# Capstone can print a named SPR, decimal or hexadecimal operand.
NOOP = re.compile(
    rb"/\* mfspr[ \t]+r?([0-9]{1,2})[ \t]*,[ \t]*(TBL|TBU|268|269|0x10c|0x10d)"
    rb"[ \t]*: unsupported SPR -- no-op \*/;",
    re.IGNORECASE,
)
MARKER = re.compile(rb"/\* hs-timebase (TBL|TBU) \*/")


def patch_source(source: bytes) -> tuple[bytes, dict]:
    counts = {"TBL": 0, "TBU": 0}

    def replace(match):
        reg = int(match.group(1))
        if not 0 <= reg < 32:
            raise ValueError(f"Invalid mfspr destination register: {reg}")
        spr = match.group(2).upper()
        kind = "TBL" if spr in (b"TBL", b"268", b"0X10C") else "TBU"
        counts[kind] += 1
        expr = "ppu_timebase_now()" if kind == "TBL" else "(ppu_timebase_now() >> 32)"
        return f"ctx->gpr[{reg}] = {expr}; /* hs-timebase {kind} */".encode("ascii")

    result = NOOP.sub(replace, source)
    return result, counts


def patch_lift(directory: Path, check_cancel=lambda: None) -> dict:
    """Atomic per-file updates; idempotent if interrupted and resumed.

    Only C/C++ translation units are scanned. No header or cache is deleted.
    Count existing markers as well, to report a resumed migration accurately.
    """
    sources = sorted((*directory.glob("*.cpp"), *directory.glob("*.c")))
    if not sources:
        raise ValueError("No generated PPU translation units found")
    changed_files = 0
    counts = {"TBL": 0, "TBU": 0}
    new_counts = {"TBL": 0, "TBU": 0}
    for path in sources:
        check_cancel()
        old = path.read_bytes()
        new, added = patch_source(old)
        for key in new_counts:
            new_counts[key] += added[key]
        for marker in MARKER.finditer(new):
            counts[marker.group(1).decode("ascii")] += 1
        if new != old:
            tmp = path.with_name(path.name + ".hs-timebase.tmp")
            tmp.write_bytes(new)
            os.replace(tmp, path)
            changed_files += 1
    return {"profile": PROFILE, "scanned_files": len(sources),
            "changed_files": changed_files, "TBL": counts["TBL"], "TBU": counts["TBU"],
            "new_TBL": new_counts["TBL"], "new_TBU": new_counts["TBU"]}
