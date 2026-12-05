# Third-party software

DivineBlade's own code is MIT (LICENSE). The AppImage also carries:

| Component | Licence | Where |
|---|---|---|
| ps3recomp (JonathanDC64 fork of sp00nznet/ps3recomp), at the commit in `ps3recomp.pin` | MIT, © Ned Heller / sp00nznet and contributors | `ps3recomp/`, and compiled into `runtime/` |
| SDL 3, glslang, SPIRV-Tools, volk, Vulkan headers (fetched by ps3recomp's build at pinned versions) | zlib; BSD-3/Apache-2.0; Apache-2.0; MIT; Apache-2.0/MIT | compiled into `runtime/` |
| vkd3d 2.1, unchanged | LGPL 2.1 or later | `runtime/lib/` (shared libraries, replaceable), licence in `runtime/licenses/vkd3d/` |
| LLVM 22.1.8 (clang, lld, libc++), trimmed from LLVM's release | Apache-2.0 with LLVM exception | `toolchain/llvm/` |
| libxml2 2.9.14, every option off | MIT | `toolchain/llvm/lib/`, licence in `toolchain/llvm/licenses/libxml2/` |
| glibc, Linux headers, libgcc from Ubuntu 22.04 (link sysroot only) | LGPL 2.1+ / GPL-2.0 with syscall note / GPL-3.0 with GCC runtime exception | `toolchain/sysroot/` |
| CPython 3.12 (python-build-standalone 20261201), Tcl/Tk 9.0 | PSF; BSD-style | `python/` |
| capstone, pycryptodome, construct, tabulate, tqdm, cmake, ninja (PyPI) | BSD / BSD+Public Domain / MIT / MIT / MPL-2.0+MIT / BSD-3 / Apache-2.0 | `python/lib/python3.12/site-packages/` |

The build approach (runtime built in CI with a pinned LLVM on the oldest supported glibc; only the game's code
compiled on the player's machine) follows Soulbrandt (MIT, © Jonathan Del Corpo), https://github.com/JonathanDC64/Soulbrandt.

Heavenly Sword is © Sony Interactive Entertainment. No part of the game is in this repository or the AppImage.
