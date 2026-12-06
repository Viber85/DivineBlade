#!/bin/bash
# Assemble the DivineBlade AppDir and pack it. Run by CI (.github/workflows/build.yml)
# after the runtime, the smoke port and the toolchain exist. Every input is named
# by an environment variable; nothing is downloaded here except what is listed in
# the workflow with its checksum.
#
#   REPO            this repository's checkout
#   PS3RECOMP_DIR   ps3recomp at the pinned commit
#   RUNTIME_EXPORT  packaging/export_runtime.py's output
#   SMOKE_EXE       the port built against the smoke title, and SMOKE_ELF its image
#   LLVM_DIR        the trimmed LLVM (bin/clang, bin/ld.lld, lib/clang, libc++)
#   SYSROOT_DIR     the glibc/libgcc sysroot the device links against
#   PYTHON_DIR      python-build-standalone, with ps3recomp's requirements, cmake and ninja installed
#   APPIMAGETOOL    appimagetool
#   OUT             the AppImage to write
set -euo pipefail
: "${REPO:?}" "${PS3RECOMP_DIR:?}" "${RUNTIME_EXPORT:?}" "${SMOKE_EXE:?}" "${SMOKE_ELF:?}"
: "${LLVM_DIR:?}" "${SYSROOT_DIR:?}" "${PYTHON_DIR:?}" "${APPIMAGETOOL:?}" "${OUT:?}"

APPDIR="${APPDIR_OUT:-$PWD/AppDir}"
rm -rf "$APPDIR"
mkdir -p "$APPDIR"/{app,smoke,toolchain}

# The launcher, the port sources and the pin.
cp "$REPO/VERSION" "$REPO/ps3recomp.pin" "$REPO/LICENSE" "$REPO/NOTICE.md" "$APPDIR/app/"
cp -r "$REPO/port" "$REPO/launcher" "$APPDIR/app/"
find "$APPDIR/app" -name __pycache__ -prune -exec rm -rf {} +
# What the rest of the AppImage is made from: a small update's app files run only on the same base.
python3 "$REPO/packaging/base_id.py" "$REPO" > "$APPDIR/app/BASE_ID"

# ps3recomp at the pin: its tools (the lifters) and the sources the port compiles.
pin="$(sed -n 's/^commit=//p' "$REPO/ps3recomp.pin")"
[ "$(git -C "$PS3RECOMP_DIR" rev-parse HEAD)" = "$pin" ] || { echo "ps3recomp is not at the pin"; exit 1; }
mkdir -p "$APPDIR/ps3recomp"
git -C "$PS3RECOMP_DIR" archive --format=tar HEAD | tar -x -C "$APPDIR/ps3recomp"
echo "$pin" > "$APPDIR/ps3recomp/DIVINEBLADE_PIN"

# The prebuilt runtime, and the smoke port for the launcher's runtime tests.
[ "$(cat "$RUNTIME_EXPORT/PIN")" = "$pin" ] || { echo "the runtime was not built from the pin"; exit 1; }
cp -r "$RUNTIME_EXPORT" "$APPDIR/runtime"
cp "$SMOKE_EXE" "$APPDIR/smoke/divineblade-smoke"
cp "$SMOKE_ELF" "$APPDIR/smoke/smoke.elf"

# Toolchain and Python.
cp -a "$LLVM_DIR" "$APPDIR/toolchain/llvm"
cp -a "$SYSROOT_DIR" "$APPDIR/toolchain/sysroot"
cp -a "$PYTHON_DIR" "$APPDIR/python"
find "$APPDIR/python" -name __pycache__ -prune -exec rm -rf {} +

# Desktop integration.
install -m 755 "$REPO/packaging/appimage/AppRun" "$APPDIR/AppRun"
cp "$REPO/packaging/appimage/divineblade.desktop" "$APPDIR/"
cp "$REPO/packaging/appimage/divineblade.svg" "$APPDIR/"
# File managers read .DirIcon as the AppImage's icon, and it must be a PNG.
rsvg-convert -w 256 -h 256 "$REPO/packaging/appimage/divineblade.svg" -o "$APPDIR/divineblade.png"
ln -s divineblade.png "$APPDIR/.DirIcon"

du -sh "$APPDIR"/* | sort -h
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL" --no-appstream "$APPDIR" "$OUT"

# The app files alone, for small updates (launcher/divineblade/updater.py), and their description.
APP_ARCHIVE="$(dirname "$OUT")/DivineBlade-app.tar.gz"
tar --sort=name --owner=0 --group=0 --numeric-owner -C "$APPDIR/app" -czf "$APP_ARCHIVE" .
python3 - "$APP_ARCHIVE" "$APPDIR/app" > "$(dirname "$OUT")/DivineBlade-app.json" <<'PY'
import hashlib, json, os, sys
archive, app = sys.argv[1], sys.argv[2]
print(json.dumps({
    "version": open(os.path.join(app, "VERSION")).read().strip(),
    "base_id": open(os.path.join(app, "BASE_ID")).read().strip(),
    "sha256": hashlib.sha256(open(archive, "rb").read()).hexdigest(),
    "size": os.path.getsize(archive),
}, indent=2))
PY
cat "$(dirname "$OUT")/DivineBlade-app.json"
sha256sum "$OUT" | awk -v n="$(basename "$OUT")" '{print $1 "  " n}' > "$OUT.sha256"
ls -la "$OUT" "$OUT.sha256"
