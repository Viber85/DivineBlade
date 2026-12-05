#!/usr/bin/env python3
"""Copy a built runtime into a relocatable folder (the AppImage's runtime/).

    export_runtime.py --build rt --vkd3d <prefix> --pin <commit> --out AppDir/runtime

The folder holds:
    libps3recomp_runtime.a
    deps/*.a                              the static libraries it links (SDL3, glslang, SPIRV-Tools)
    ps3recomp_runtime_deps.cmake          the same list, relative to this folder
    divineblade_runtime_defs.cmake        the runtime's public compile definitions, and its shared libraries
    lib/libvkd3d*.so.1                    vkd3d, LGPL, beside it (found through LD_LIBRARY_PATH)
    licenses/vkd3d/
    PIN                                   the ps3recomp commit it was built from

port/CMakeLists.txt reads it through -DPS3RECOMP_BUILD_DIR.
"""
from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

VKD3D_LIBS = ("libvkd3d.so.1", "libvkd3d-utils.so.1", "libvkd3d-shader.so.1")


def read_cmake_list(path: Path, variable: str) -> list[str]:
    text = path.read_text()
    m = re.search(r"set\(\s*%s\s+(.*?)\)" % re.escape(variable), text, re.S)
    if not m:
        raise SystemExit(f"{path}: no set({variable} ...)")
    items = re.findall(r'"([^"]*)"|(\S+)', m.group(1))
    values = []
    for quoted, bare in items:
        for part in (quoted or bare).split(";"):
            if part:
                values.append(part)
    return values


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", type=Path, required=True, help="packaging/runtime build folder")
    ap.add_argument("--vkd3d", type=Path, required=True, help="vkd3d install prefix")
    ap.add_argument("--pin", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    export = args.build / "divineblade_runtime_export.cmake"
    defs = read_cmake_list(export, "DIVINEBLADE_RUNTIME_DEFS")
    rtdir = Path(read_cmake_list(export, "DIVINEBLADE_RUNTIME_DIR")[0])
    out = args.out
    if out.exists():
        shutil.rmtree(out)
    (out / "deps").mkdir(parents=True)
    (out / "lib").mkdir()

    shutil.copy2(rtdir / "libps3recomp_runtime.a", out / "libps3recomp_runtime.a")
    deps = read_cmake_list(rtdir / "ps3recomp_runtime_deps.cmake", "PS3RECOMP_RUNTIME_DEPS")
    names = []
    for index, dep in enumerate(deps):
        src = Path(dep)
        name = src.name if src.name not in names else f"{index}_{src.name}"
        shutil.copy2(src, out / "deps" / name)
        names.append(name)
    (out / "ps3recomp_runtime_deps.cmake").write_text(
        "# The static libraries this runtime links, in link order (relocatable copy of ps3recomp's file).\n"
        "set(PS3RECOMP_RUNTIME_DEPS\n"
        + "".join(f'    "${{CMAKE_CURRENT_LIST_DIR}}/deps/{n}"\n' for n in names)
        + ")\n"
    )

    shared = []
    for lib in VKD3D_LIBS:
        src = (args.vkd3d / "lib" / lib).resolve()
        if not src.exists():
            raise SystemExit(f"missing {args.vkd3d / 'lib' / lib}")
        shutil.copy2(src, out / "lib" / lib)
        shared.append(lib)
    lic = args.vkd3d / "share" / "licenses" / "vkd3d"
    if lic.is_dir():
        shutil.copytree(lic, out / "licenses" / "vkd3d")

    (out / "divineblade_runtime_defs.cmake").write_text(
        "# The runtime's public compile definitions and the shared libraries it needs at link time.\n"
        f'set(DIVINEBLADE_RUNTIME_DEFS "{";".join(defs)}")\n'
        "set(DIVINEBLADE_RUNTIME_SHARED\n"
        + "".join(f'    "${{CMAKE_CURRENT_LIST_DIR}}/lib/{n}"\n' for n in shared)
        + ")\n"
    )
    (out / "PIN").write_text(args.pin + "\n")
    print(f"runtime exported to {out}: {len(names)} static deps, {len(shared)} shared, defs {defs}")


if __name__ == "__main__":
    main()
