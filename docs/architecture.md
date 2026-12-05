# Architecture

## Three parts

```
ps3recomp (pinned, never changed)     port/ (our C++)                  launcher/ (Python)
  tools/  lifters  ──────────────┐      CMakeLists.txt                   pipeline: lift → build
  runtime/, libs/  HLE, LV2, RSX │      hs_port.cpp (game code)          run: running + log
                                 │                                       checks: tests
                                 ▼                                       updater: AppImage
                 work/recomp, work/spu (from your EBOOT)
                                 │
                                 ▼
                 work/build/divineblade  ← lift + port + prebuilt runtime
```

- **ps3recomp** provides the lifters (PPU and SPU), the runtime (LV2 syscalls, HLE firmware modules, SPURS, cellGcm), the renderer and the boot harness (`runtime/ppu/tests/boot_main.cpp`). It is pinned to one commit. Moving the pin is a commit of its own, and CI checks that the AppImage carries exactly that commit.
- **port/** is everything specific to Heavenly Sword. Rule: game code goes here as normal C++ (function overrides through `--override-funcs`, instruction hooks through `--insn-hooks`, our own HLE), never as a text patch of someone else's code. A fix that helps every game goes to ps3recomp as a pull request, and the pin moves.
- **launcher/** runs the steps and the tests. It has no PS3 knowledge of its own; everything it knows about the game is in `game.py` (hash, entry point, lifter options).

## Renderer

`RSX_BACKEND` selects the route in ps3recomp's `rsx_out` switch:

| Value | What it is |
|---|---|
| `vulkan` | the new portable renderer (rsxcore) on Vulkan: frames in flight, asynchronous work. **Default.** |
| `legacy` | the old renderer through vkd3d (D3D12 on Vulkan). A fallback; its authors no longer develop it. |
| `null` | no window and no GPU; every command is validated. For tests. |

If Vulkan fails to start, the switch falls back to legacy and says so in the log.

## What is built where

| | Where | With |
|---|---|---|
| runtime (`libps3recomp_runtime.a` + SDL3, glslang, SPIRV-Tools), vkd3d | CI, ubuntu-22.04 | LLVM 22.1.8, static libc++ |
| smoke port (test) | CI | the same |
| lift (PPU, SPU) | your machine | the AppImage's Python, ps3recomp's lifters |
| game (lift + port + link) | your machine | the same LLVM from the AppImage, the AppImage's glibc 2.35 sysroot |

The same compiler on both sides means the same ABI. The sysroot means the machine needs no `glibc-devel` or `libstdc++`. The game links against glibc 2.35, so it runs on every newer distribution.

## Tests

- **CI:** the launcher's unit tests; the runtime; the port on ps3recomp's synthetic smoke program (loader, NID bridge, LV2, guest thread, frame clock, 3 frames through the FIFO), run on the null and on the Vulkan renderer (lavapipe); the AppImage; then, in clean containers (Fedora 41, Arch, Ubuntu 24.04, no compiler), the AppImage builds the port by itself and runs it.
- **On the device (Tests tab):** system check; the same smoke program on the null and Vulkan renderers on your GPU; the game boot test with boot stages (runner, EBOOT, renderer, main thread, cellGame BootCheck, first frame, 10 s of steady drawing), fps from the game's flip count, and unlifted SPU programs; renderer comparison.

## Unlifted SPU programs

SPU job code the game uploads at run time is matched by fingerprint against the lifted set. A program with no match logs `[spurs-job] dispatch MISS fp=… size=…`; the launcher sets `SPU_DUMP_MISS` so the runtime saves it to `~/.local/share/DivineBlade/spu_misses`, and the boot test reports how many distinct ones it saw.

## Fps

`DIVINEBLADE_STATS=1` (the launcher sets it) prints `[divineblade-stats] ... fps=` every second from the number of flips the game requested. That is the game's real frame rate, not the window's refresh.
