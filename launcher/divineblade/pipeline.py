"""The steps from the player's EBOOT.ELF to a runnable game.

    ps3recomp  the pinned toolkit sources (shipped in the AppImage, cloned in a checkout)
    lift-ppu   ppu_loader + ppu_lifter + the HLE NID table      -> work/recomp
    lift-spu   extract the SPU images + lift them + registration -> work/spu
    build      CMake + Ninja: lifted code + port + runtime        -> work/build/divineblade

Each step writes a stamp of the inputs it succeeded with. An unchanged step is
skipped; an update that changes the pin, the lifter options or the port
sources re-runs exactly the steps that depend on them.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from . import game, paths, timebase
from .jobs import Job, Stamp, StepFailed, fingerprint, tree_fingerprint
from .settings import Settings

PIPELINE_VERSION = 1  # bump to force every step to run again after a launcher change


def read_pin(root: Path | None = None) -> dict:
    pin = {}
    text = ((root or paths.source_root()) / "ps3recomp.pin").read_text()
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            pin[key.strip()] = value.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", pin.get("commit", "")):
        raise StepFailed("ps3recomp.pin has no valid commit")
    return pin


def stamp(name: str) -> Stamp:
    return Stamp(paths.work_dir() / "stamps" / f"{name}.json")


def memory_available_gb() -> float:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) / (1024 * 1024)
    except OSError:
        pass
    return 8.0


def default_jobs() -> int:
    """Compile jobs that fit: a lifted chunk of 150k lines needs about 2.5 GB at -O1."""
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 2)
    by_memory = int(max(1.0, (memory_available_gb() - 2.0) // 2.5))
    return max(1, min(cores, by_memory))


# --- ps3recomp ---------------------------------------------------------------

def ensure_ps3recomp(job: Job) -> Path:
    """The pinned ps3recomp sources, verified (and cloned in a developer checkout)."""
    pin = read_pin()
    target = paths.ps3recomp_dir()
    shipped = target / "DIVINEBLADE_PIN"
    if shipped.exists():
        if shipped.read_text().strip() != pin["commit"]:
            raise StepFailed("The ps3recomp in the AppImage is not from the commit in ps3recomp.pin")
        return target
    if (target / ".git").exists():
        head = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], capture_output=True, text=True)
        if head.stdout.strip() == pin["commit"]:
            return target
        job.log(f"ps3recomp: checking out the pinned commit {pin['commit'][:12]}")
        job.run(["git", "-C", target, "fetch", "--filter=blob:none", "origin", pin["commit"]])
        job.run(["git", "-C", target, "checkout", "--detach", pin["commit"]])
        return target
    job.log(f"ps3recomp: cloning {pin['repo']} @ {pin['commit'][:12]}")
    target.parent.mkdir(parents=True, exist_ok=True)
    job.run(["git", "clone", "--filter=blob:none", "--no-checkout", pin["repo"], target])
    job.run(["git", "-C", target, "checkout", "--detach", pin["commit"]])
    return target


def tool(ps3recomp: Path, name: str) -> list[str]:
    return [paths.python(), str(ps3recomp / "tools" / name)]


# --- lift-ppu ----------------------------------------------------------------

def lift_inputs(settings: Settings, elf: game.ElfInfo) -> dict:
    options = dict(game.LIFT_OPTIONS, shadow_stack=settings.shadow_stack)
    result = {
        "pipeline": PIPELINE_VERSION,
        "elf": elf.sha256,
        "ps3recomp": read_pin()["commit"],
        "options": fingerprint(options),
    }
    if elf.known and result["ps3recomp"] == timebase.PIN:
        result["timebase"] = timebase.PROFILE
    return result


def repair_timebase(job: Job, directory: Path) -> dict:
    try:
        info = timebase.patch_lift(directory, job.check_cancel)
    except (OSError, ValueError) as exc:
        raise StepFailed(f"PPU timebase repair failed: {exc}") from exc
    job.log(f"PPU timebase: TBL={info['TBL']}, TBU={info['TBU']}; "
            f"{info['changed_files']} of {info['scanned_files']} source files modified")
    if not (info["TBL"] or info["TBU"]):
        job.log("PPU timebase: no unsupported TBL/TBU comments found; no repair was applied.")
    return info


def checked_elf(settings: Settings, job: Job) -> game.ElfInfo:
    if not settings.eboot_elf:
        raise StepFailed("No EBOOT.ELF chosen (Game tab).")
    elf = game.inspect_elf(Path(settings.eboot_elf))
    if not elf.known:
        job.log(
            f"WARNING: SHA-256 {elf.sha256} is not the known version ({game.TITLE_ID} {game.APP_VER}). "
            "Continuing, but the port is made for exactly that version."
        )
    return elf


def lift_ppu(job: Job, settings: Settings, force: bool = False) -> Path:
    ps3recomp = ensure_ps3recomp(job)
    elf = checked_elf(settings, job)
    out = paths.work_dir() / "recomp"
    st = stamp("lift-ppu")
    inputs = lift_inputs(settings, elf)
    if not force and st.matches(inputs) and (out / "ppu_recomp.h").exists():
        job.log("Lift PPU: unchanged, skipping.")
        return out
    # Migrate only the verified previous lift of the same ELF, pin and options.
    # Preserve the old stamp until every file is repaired; a cancelled migration
    # is safely repeatable because the transformation is idempotent.
    legacy = {k: v for k, v in inputs.items() if k != "timebase"}
    if ("timebase" in inputs and not force and st.matches(legacy)
            and (out / "ppu_recomp.h").exists()):
        job.log("Lift PPU: migrating existing lift in place; no re-lift.")
        info = repair_timebase(job, out)
        st.write(inputs, files=info["scanned_files"], timebase=info)
        job.progress(1.0, "PPU timebase migration done")
        return out
    st.clear()
    loader = paths.work_dir() / "loader"
    staging = paths.work_dir() / "recomp.new"
    for d in (loader, staging):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)

    job.progress(0.05, "Analysing the ELF (ppu_loader)")
    job.run(tool(ps3recomp, "ppu_loader.py") + [elf.path, "-o", loader])
    name = elf.path.stem
    functions = loader / f"{name}.functions.json"
    imports = loader / f"{name}.imports.json"
    if not functions.exists() or not imports.exists():
        raise StepFailed("ppu_loader did not write the functions/imports JSON")

    job.progress(0.15, "Translating PPU code to C++ (ppu_lifter)")
    opts = game.LIFT_OPTIONS
    cmd = tool(ps3recomp, "ppu_lifter.py") + [
        elf.path,
        "--functions", functions,
        "--hle-stubs", imports,
        "--code-end", hex(opts["code_end"]),
        "--chunk-lines", str(opts["chunk_lines"]),
        "--jobs", str(settings.build_jobs or default_jobs()),
        "--output", staging,
    ]
    if settings.shadow_stack:
        cmd.append("--shadow-stack")
    if opts["override_funcs"]:
        cmd += ["--override-funcs", ",".join(opts["override_funcs"])]
    if opts["insn_hooks"]:
        cmd += ["--insn-hooks", ",".join(opts["insn_hooks"])]
    job.run(cmd)

    job.progress(0.9, "HLE NID table")
    job.run(tool(ps3recomp, "gen_hle_nids.py") + ["--all", "--out", staging / "hle_nid_table.cpp"])
    if not (staging / "ppu_recomp.h").exists():
        raise StepFailed("The lifter did not write ppu_recomp.h")

    info = repair_timebase(job, staging) if "timebase" in inputs else None
    shutil.rmtree(out, ignore_errors=True)
    staging.rename(out)
    chunks = len(list(out.glob("*.cpp"))) + len(list(out.glob("*.c")))
    st.write(inputs, files=chunks, **({"timebase": info} if info is not None else {}))
    job.progress(1.0, f"Lift PPU done ({chunks} files)")
    return out


# --- lift-spu ----------------------------------------------------------------

def spu_inputs(elf) -> dict:
    return {"pipeline": PIPELINE_VERSION, "elf": elf.sha256, "ps3recomp": read_pin()["commit"],
            "raw": fingerprint(game.SPU_RAW_IMAGES)}


def add_raw_spu_images(job: Job, ps3recomp: Path, elf, images: Path) -> None:
    """The game's raw SPU programs (game.SPU_RAW_IMAGES), wrapped as SPU ELFs beside the extracted ones."""
    for raw in game.SPU_RAW_IMAGES:
        data = game.read_vaddr(elf.path, raw["vaddr"], raw["size"])
        found = game.fnv1a64(data)
        if found != raw["fp"]:
            job.log(f"WARNING: {raw['name']} at 0x{raw['vaddr']:08X} has fingerprint 0x{found:016X}, not "
                    f"0x{raw['fp']:016X}; the runtime would not find it, so it is left out.")
            continue
        blob = images / f"{raw['name']}.bin"
        blob.write_bytes(data)
        job.run(tool(ps3recomp, "wrap_spu_elf.py") + [
            blob, "--base", hex(raw["ls"]), "--entry", hex(raw.get("entry", raw["ls"])),
            "--out", images / f"{raw['name']}.elf"])
        blob.unlink()
        job.log(f"Raw SPU program {raw['name']}: {raw['size']} bytes at LS 0x{raw['ls']:X}")


def lift_spu(job: Job, settings: Settings, force: bool = False) -> Path:
    ps3recomp = ensure_ps3recomp(job)
    elf = checked_elf(settings, job)
    out = paths.work_dir() / "spu"
    st = stamp("lift-spu")
    inputs = spu_inputs(elf)
    if not force and st.matches(inputs) and out.exists():
        job.log("Lift SPU: unchanged, skipping.")
        return out
    st.clear()
    images = paths.work_dir() / "spu_images"
    staging = paths.work_dir() / "spu.new"
    for d in (images, staging):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    job.progress(0.1, "Extracting SPU programs from the EBOOT")
    # It exits 1 when the EBOOT embeds no SPU ELF; the raw programs below may still be there.
    job.run(tool(ps3recomp, "extract_spu_images.py") + [elf.path, "--output", images], check=False)
    job.log(f"Embedded SPU ELFs found: {len(list(images.glob('*.elf')))}")
    add_raw_spu_images(job, ps3recomp, elf, images)
    count = len(list(images.glob("*.elf")))
    job.log(f"SPU programs to lift: {count}")
    if count:
        job.progress(0.3, f"Translating {count} SPU programs (spu_lifter)")
        job.run(tool(ps3recomp, "build_spu_workloads.py") + [
            "--images", images,
            "--lifted", staging,
            "--out", staging / "spu_workloads.c",
            "--register-fn", "divineblade_spu_register_all",
            "--constructor",
            "--title", game.TITLE,
        ])
    shutil.rmtree(out, ignore_errors=True)
    staging.rename(out)
    st.write(inputs, images=count)
    job.progress(1.0, f"Lift SPU done ({count} programs)")
    return out


# --- build -------------------------------------------------------------------

NINJA_PROGRESS = re.compile(r"^\[(\d+)/(\d+)\]")


def build_dir() -> Path:
    return paths.work_dir() / "build"


def executable() -> Path:
    return build_dir() / "divineblade"


def runtime_identity() -> str:
    """Identify the packaged base, or an external prebuilt runtime at the same path."""
    app = paths.bundled_app()
    if app and (app / "BASE_ID").is_file():
        return (app / "BASE_ID").read_text().strip()
    runtime = paths.runtime_build_dir()
    if runtime:
        archive = runtime / "libps3recomp_runtime.a"
        if archive.exists():
            st = archive.stat()
            return f"{st.st_size}:{st.st_mtime_ns}"
    return "source"


def build_inputs(settings: Settings) -> dict:
    tc = paths.toolchain()
    return {
        "pipeline": PIPELINE_VERSION,
        "ps3recomp": read_pin()["commit"],
        "port": tree_fingerprint(paths.port_dir()),
        "lift_ppu": (stamp("lift-ppu").read() or {}).get("inputs"),
        "lift_spu": (stamp("lift-spu").read() or {}).get("inputs"),
        "runtime": str(paths.runtime_build_dir() or "source"),
        # Same path across AppImage updates is not proof of the same runtime.
        "runtime_base": runtime_identity(),
        "toolchain": [tc["cc"], tc["cxx"], tc["cflags"], tc["cxxflags"], tc["ldflags"]],
        "optimize": settings.optimize,
        "shadow_stack": settings.shadow_stack,
    }


def cmake_home(bdir: Path) -> str | None:
    """The source directory a build directory was configured from."""
    try:
        for line in (bdir / "CMakeCache.txt").read_text(errors="replace").splitlines():
            if line.startswith("CMAKE_HOME_DIRECTORY:"):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return None


def build(job: Job, settings: Settings, force: bool = False) -> Path:
    from . import __version__

    ps3recomp = ensure_ps3recomp(job)
    recomp = paths.work_dir() / "recomp"
    if not (recomp / "ppu_recomp.h").exists():
        raise StepFailed("There is no PPU lift: run Lift PPU first.")
    # A direct Build click must not silently use the old timebase lift.
    # Synthetic CI fixtures and unknown ELF revisions are unaffected.
    if settings.eboot_elf:
        elf = game.inspect_elf(Path(settings.eboot_elf))
        wanted = lift_inputs(settings, elf)
        if "timebase" in wanted and not stamp("lift-ppu").matches(wanted):
            legacy = {k: v for k, v in wanted.items() if k != "timebase"}
            if stamp("lift-ppu").matches(legacy):
                lift_ppu(job, settings)
            else:
                raise StepFailed("PPU lift is stale: run Prepare game before building.")
    st = stamp("build")
    inputs = build_inputs(settings)
    if not force and st.matches(inputs) and executable().exists():
        job.log("Build: unchanged, skipping.")
        return executable()
    st.clear()
    tc = paths.toolchain()
    bdir = build_dir()
    configured = (bdir / "CMakeCache.txt").exists()
    cache = bdir / "divineblade-configure.json"
    configure_args = {
        "toolchain": inputs["toolchain"],
        "ps3recomp": str(ps3recomp),
        "runtime": inputs["runtime"],
        "runtime_base": inputs["runtime_base"],
        "optimize": settings.optimize,
        "shadow": settings.shadow_stack,
        "version": __version__,
    }
    if force or not configured or not cache.exists() or cache.read_text() != fingerprint(configure_args):
        if force or (configured and not cache.exists()):
            shutil.rmtree(bdir, ignore_errors=True)
        elif configured and cmake_home(bdir) != str(paths.port_dir()):
            # Configured from another place (an AppImage mount of an older launcher): CMake refuses to
            # reconfigure, so start the configuration again. This can require a clean rebuild.
            job.log(f"Build: configured from {cmake_home(bdir)}, configuring again")
            (bdir / "CMakeCache.txt").unlink(missing_ok=True)
            shutil.rmtree(bdir / "CMakeFiles", ignore_errors=True)
        job.progress(0.02, "CMake configure")
        env = dict(os.environ, CFLAGS=tc["cflags"], CXXFLAGS=tc["cxxflags"], LDFLAGS=tc["ldflags"])
        cmd = [
            tc["cmake"], "-S", paths.port_dir(), "-B", bdir, "-G", "Ninja",
            f"-DCMAKE_MAKE_PROGRAM={tc['ninja']}",
            f"-DCMAKE_C_COMPILER={tc['cc']}",
            f"-DCMAKE_CXX_COMPILER={tc['cxx']}",
            "-DCMAKE_BUILD_TYPE=Release",
            f"-DPS3RECOMP_DIR={ps3recomp}",
            f"-DRECOMP_DIR={recomp}",
            f"-DSPU_DIR={paths.work_dir() / 'spu'}",
            f"-DDIVINEBLADE_LIFT_OPT=-{settings.optimize}",
            f"-DDIVINEBLADE_SHADOW_STACK={'ON' if settings.shadow_stack else 'OFF'}",
            f"-DDIVINEBLADE_VERSION={__version__}",
            f"-DPython3_EXECUTABLE={paths.python()}",
        ]
        runtime = paths.runtime_build_dir()
        if runtime:
            cmd.append(f"-DPS3RECOMP_BUILD_DIR={runtime}")
        job.run(cmd, env=env)
        cache.write_text(fingerprint(configure_args))

    jobs = settings.build_jobs or default_jobs()
    if configured and not force:
        job.log("Build: incremental (Ninja reuses unchanged objects).")
    job.log(f"Build: {jobs} parallel jobs ({memory_available_gb():.1f} GB of RAM free)")

    def on_line(line: str) -> None:
        m = NINJA_PROGRESS.match(line)
        if m:
            done, total = int(m.group(1)), int(m.group(2))
            job.progress(0.05 + 0.95 * done / max(total, 1), f"Compiling {done}/{total}")

    job.run([tc["cmake"], "--build", bdir, "--target", "divineblade", "--", f"-j{jobs}"], on_line=on_line)
    if not executable().exists():
        raise StepFailed("The build succeeded, but there is no divineblade executable")
    st.write(inputs)
    job.progress(1.0, "Build done")
    return executable()


# --- status ------------------------------------------------------------------

def status(settings: Settings) -> dict[str, str]:
    """Each step: 'ok', 'stale' (inputs changed, e.g. after an update) or 'missing'."""
    result = {}
    try:
        elf = game.inspect_elf(Path(settings.eboot_elf)) if settings.eboot_elf else None
    except game.GameError:
        elf = None
    checks = [
        ("lift-ppu", (lambda: lift_inputs(settings, elf)) if elf else None, paths.work_dir() / "recomp" / "ppu_recomp.h"),
        ("lift-spu", (lambda: spu_inputs(elf)) if elf else None, paths.work_dir() / "spu"),
        ("build", lambda: build_inputs(settings), executable()),
    ]
    for name, inputs_fn, output in checks:
        st = stamp(name)
        if not output.exists() or st.read() is None:
            result[name] = "missing"
        elif inputs_fn is None:
            result[name] = "ok"
        else:
            try:
                result[name] = "ok" if st.matches(inputs_fn()) else "stale"
            except Exception:  # noqa: BLE001 - a status read must never fail the UI
                result[name] = "stale"
    # A stale/missing lift also makes its dependent build stale, even when the
    # last build stamp still matches the old lift's stamp.
    if result["build"] == "ok" and any(result[k] != "ok" for k in ("lift-ppu", "lift-spu")):
        result["build"] = "stale"
    return result


def build_all(job: Job, settings: Settings, force: bool = False) -> Path:
    """Every step in order, each reused when unchanged."""
    steps = [("Lift PPU", lift_ppu), ("Lift SPU", lift_spu), ("Build", build)]
    parent = job.progress
    result = None
    for index, (label, step) in enumerate(steps):
        job.check_cancel()
        job.progress = lambda f, text, i=index: parent((i + f) / len(steps), text)
        job.log(f"=== {label} ===")
        result = step(job, settings, force=force)
    job.progress = parent
    return result
