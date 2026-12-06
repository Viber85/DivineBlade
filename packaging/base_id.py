#!/usr/bin/env python3
"""The id of an AppImage's base: everything but its app files (the launcher and the port's sources).

Two AppImages with the same id carry the same toolchain, sysroot, Python and prebuilt runtime, so the app files of
one run on the other (launcher/divineblade/updater.py, small updates). The id is a hash of what those parts are
made from: the ps3recomp pin, the packaging scripts and the CI workflow that builds them. Conservative on purpose:
any change there asks for a full update.

    python3 packaging/base_id.py [repository root]
"""
import hashlib
import sys
from pathlib import Path

INPUTS = ["ps3recomp.pin", ".github/workflows/build.yml", "packaging"]


def base_id(root: Path) -> str:
    files = []
    for name in INPUTS:
        path = root / name
        files += sorted(p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts) if path.is_dir() \
            else [path]
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:20]


if __name__ == "__main__":
    print(base_id(Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1])))
