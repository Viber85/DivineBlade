#!/usr/bin/env python3
"""Build the link sysroot the AppImage's clang uses on the player's machine.

    make_sysroot.py --out sysroot

Run on the CI's ubuntu-22.04 (the oldest glibc DivineBlade supports, 2.35):
downloads that release's glibc, kernel and libgcc development packages with
apt-get download (no install), unpacks them, and turns their absolute
symlinks into relative ones so the tree works wherever the AppImage is
mounted. The device then needs no libc6-dev or glibc-devel of its own.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGES = ["libc6", "libc6-dev", "linux-libc-dev", "libgcc-s1", "libgcc-{gcc}-dev", "libcrypt1", "libcrypt-dev"]
DROP = ["usr/share/doc", "usr/share/man", "usr/share/info", "usr/share/lintian", "usr/share/locale",
        "usr/lib/x86_64-linux-gnu/gconv", "usr/bin", "usr/sbin", "sbin", "bin", "etc", "usr/libexec"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--gcc", default="12", help="the libgcc-N-dev to take crtbegin.o and libgcc.a from")
    args = ap.parse_args()
    out = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["apt-get", "download", *(p.format(gcc=args.gcc) for p in PACKAGES)], cwd=tmp, check=True)
        for deb in sorted(Path(tmp).glob("*.deb")):
            print("unpack", deb.name)
            subprocess.run(["dpkg-deb", "-x", str(deb), str(out)], check=True)
    for rel in DROP:
        shutil.rmtree(out / rel, ignore_errors=True)
    # Linker scripts name /lib/x86_64-linux-gnu/...: on a merged-/usr release the
    # packages put those files under usr/lib, so give the sysroot the same links.
    for top in ("lib", "lib64"):
        if not (out / top).exists() and (out / "usr" / top).is_dir():
            (out / top).symlink_to(f"usr/{top}")
    fixed = 0
    for path in out.rglob("*"):
        if path.is_symlink():
            target = os.readlink(path)
            if target.startswith("/"):
                new = os.path.relpath(out / target.lstrip("/"), path.parent)
                path.unlink()
                path.symlink_to(new)
                fixed += 1
    missing = [p for p in out.rglob("*") if p.is_symlink() and not p.exists()]
    print(f"sysroot at {out}: {fixed} absolute links made relative; {len(missing)} dangling")
    for p in missing[:20]:
        print("  dangling:", p.relative_to(out), "->", os.readlink(p))
    for need in ("usr/include/stdio.h", "usr/lib/x86_64-linux-gnu/libc.so",
                 f"usr/lib/gcc/x86_64-linux-gnu/{args.gcc}/crtbegin.o", f"usr/lib/gcc/x86_64-linux-gnu/{args.gcc}/libgcc.a"):
        if not (out / need).exists():
            raise SystemExit(f"sysroot is missing {need}")


if __name__ == "__main__":
    main()
