# DivineBlade

*Heavenly Sword (PS3) as a native Linux program, built by static recompilation on your own machine from your own copy of the game.*

DivineBlade is a PC port of **Heavenly Sword** (BCES00078, version 1.10) made by static recompilation. The game's PS3 code is translated to C++ and compiled into an ordinary Linux program; it is not an emulator. This repository contains no part of the game: everything derived from the game (the lift and the build) is produced on your machine and stays there.

> **Status: early.** The lift → build → run chain works and is tested in CI on a synthetic PS3 program, with the new Vulkan renderer. Whether the game itself is playable is not confirmed yet. The first goals are booting it and fixing wherever it stops.

## Requirements

- x86-64 Linux with glibc 2.35 or newer (Bazzite, SteamOS, Fedora 37+, Ubuntu 22.04+, Arch, …)
- A Vulkan 1.3 driver (Mesa RADV/ANV or NVIDIA)
- 16 GB of RAM (12 GB works) and about 25 GB of free space
- Your copy of the game: the folder with `PS3_GAME`, the installed 1.10 update (RPCS3 `dev_hdd0/game/BCES00078`) and its **decrypted EBOOT.ELF** (RPCS3: *Utilities > Decrypt PS3 Binaries*)

No compiler, Python or development packages are needed: the AppImage carries everything.

## Install and first run

1. Download `DivineBlade-x86_64.AppImage` from [Releases](https://github.com/Viber85/DivineBlade/releases), make it executable and run it.
2. **Game** tab: choose the game folder and the update folder. A decrypted `EBOOT.elf` next to the update is picked up automatically; otherwise choose it.
3. **Home → Prepare game**. The lift and build run once; on an MSI Claw expect roughly 20 to 60 minutes.
4. **Play**.

## Launcher

| Tab | What it does |
|---|---|
| Home | State of every step, *Prepare game* and *Play*, live fps |
| Game | Choosing and checking the game files (TITLE_ID, version, SHA-256 of the EBOOT), the 1.10 update folder |
| Build | Lift PPU, lift SPU and build, separately or in order; job count from available RAM, optimization level, backtraces |
| Run | Renderer (Vulkan / Legacy / Null), resolution, fullscreen, extra environment variables |
| Tests | System check, runtime smoke tests (null and Vulkan), game boot test with boot stages, fps and unlifted SPU programs, renderer comparison, diagnostics export to a zip |
| Update | Checking for new releases (stable or pre-release), installing with SHA-256 verification, rolling back to the previous version. Most updates are small (launcher and port sources only, a few hundred KB); the whole AppImage is downloaded only when the toolchain or runtime changed |

Every step remembers the inputs it succeeded with: the EBOOT, the pinned runtime, the lifter options and the port's code. After an update only the steps whose inputs changed run again.

Everything also works from the command line:

```bash
./DivineBlade-x86_64.AppImage setup --game ~/Games/HeavenlySword --update ~/.config/rpcs3/dev_hdd0/game/BCES00078
```

```bash
./DivineBlade-x86_64.AppImage all
```

```bash
./DivineBlade-x86_64.AppImage test system smoke-vulkan boot --seconds 180
```

```bash
./DivineBlade-x86_64.AppImage update
```

Data lives in `~/.local/share/DivineBlade`:

- `work/`: the lift and build, derived from your game; never share them
- `runs/`: logs of every run
- `hdd0/`: the game's `/dev_hdd0`, with saves
- `spu_misses/`: SPU programs the lift does not cover yet, saved for the next lift; also game code, never share them
- `app/`, `app.previous/`: the launcher and port sources of the last small update and the one before
- `appimage`, `source`: links to the running AppImage's files and the app files in use, so the build's paths stay the same
- `diagnostics/`: zips for reporting problems; they contain logs only

## How it is built

- **Runtime:** [ps3recomp](https://github.com/JonathanDC64/ps3recomp) (JonathanDC64's fork, MIT), pinned to an exact commit in [`ps3recomp.pin`](ps3recomp.pin) and never patched. Game-specific code is in [`port/`](port/).
- **Renderer:** ps3recomp's new portable renderer with the Vulkan backend by default. The old vkd3d-based renderer stays only as a fallback.
- **Build model**, taken from [Soulbrandt](https://github.com/JonathanDC64/Soulbrandt) (Demon's Souls on the same runtime): CI builds the runtime with a pinned LLVM on the oldest supported glibc, and on your machine the same compiler builds only the game's code.

Details: [docs/architecture.md](docs/architecture.md).

## Development

```bash
git clone https://github.com/Viber85/DivineBlade && cd DivineBlade
```

```bash
PYTHONPATH=launcher python3 -m unittest discover -s tests
```

For a local build without the AppImage, point `DIVINEBLADE_PS3RECOMP` at a ps3recomp checkout and `DIVINEBLADE_RUNTIME` at a built runtime (or leave it unset to build the runtime from source). Then run `PYTHONPATH=launcher python3 -m divineblade`.

## Releasing

1. Raise the number in `VERSION` and add notes in `docs/releases/v<VERSION>.md`.
2. On GitHub: **Actions → Build → Run workflow**, branch `main`, tick **release** and run it.
   CI builds and tests the AppImage, creates the tag `v<VERSION>` and publishes the release; the launcher sees it as a new version.

Pushing a `v*` tag does the same.

## Legal

DivineBlade is not affiliated with Sony or Ninja Theory. You need your own legally obtained copy of the game to play. Do not share the lift or the build: they contain code translated from the game. Licences: [LICENSE](LICENSE) (MIT) and [NOTICE.md](NOTICE.md) for everything the AppImage carries.
