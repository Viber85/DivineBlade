"""The launcher's tests: the system, the shipped runtime, and the game itself."""
from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import __version__, game, paths, pipeline, run
from .jobs import Job, StepFailed
from .settings import Settings


@dataclass
class Check:
    name: str
    ok: bool | None  # None: a warning, not a failure
    detail: str


# --- Vulkan, through the loader itself ----------------------------------------

class _AppInfo(ctypes.Structure):
    _fields_ = [("sType", ctypes.c_int), ("pNext", ctypes.c_void_p), ("pApplicationName", ctypes.c_char_p),
                ("applicationVersion", ctypes.c_uint32), ("pEngineName", ctypes.c_char_p),
                ("engineVersion", ctypes.c_uint32), ("apiVersion", ctypes.c_uint32)]


class _InstanceInfo(ctypes.Structure):
    _fields_ = [("sType", ctypes.c_int), ("pNext", ctypes.c_void_p), ("flags", ctypes.c_uint32),
                ("pApplicationInfo", ctypes.POINTER(_AppInfo)), ("enabledLayerCount", ctypes.c_uint32),
                ("ppEnabledLayerNames", ctypes.c_void_p), ("enabledExtensionCount", ctypes.c_uint32),
                ("ppEnabledExtensionNames", ctypes.c_void_p)]


def vulkan_devices() -> list[dict]:
    """The Vulkan devices the system's loader reports: name, API version, type."""
    lib = ctypes.CDLL("libvulkan.so.1")
    app = _AppInfo(0, None, b"DivineBlade", 1, b"DivineBlade", 1, (1 << 22) | (3 << 12))
    info = _InstanceInfo(1, None, 0, ctypes.pointer(app), 0, None, 0, None)
    instance = ctypes.c_void_p()
    rc = lib.vkCreateInstance(ctypes.byref(info), None, ctypes.byref(instance))
    if rc == -9:  # VK_ERROR_INCOMPATIBLE_DRIVER
        return []
    if rc != 0:
        raise RuntimeError(f"vkCreateInstance returned {rc}")
    try:
        count = ctypes.c_uint32(0)
        lib.vkEnumeratePhysicalDevices(instance, ctypes.byref(count), None)
        handles = (ctypes.c_void_p * count.value)()
        lib.vkEnumeratePhysicalDevices(instance, ctypes.byref(count), handles)
        devices = []
        kinds = {0: "other", 1: "integrated GPU", 2: "discrete GPU", 3: "virtual GPU", 4: "CPU (software)"}
        for handle in handles:
            props = ctypes.create_string_buffer(4096)  # VkPhysicalDeviceProperties is under 1 KB
            lib.vkGetPhysicalDeviceProperties(ctypes.c_void_p(handle), props)
            api, _driver, _vendor, _device, kind = (int.from_bytes(props.raw[i:i + 4], "little") for i in range(0, 20, 4))
            name = props.raw[20:276].split(b"\x00", 1)[0].decode("utf-8", "replace")
            devices.append({
                "name": name,
                "api": f"{api >> 22}.{(api >> 12) & 0x3FF}.{api & 0xFFF}",
                "api_ok": (api >> 22, (api >> 12) & 0x3FF) >= (1, 3),
                "type": kinds.get(kind, str(kind)),
            })
        return devices
    finally:
        lib.vkDestroyInstance(instance, None)


def gamepads() -> list[str]:
    names = []
    try:
        blocks = Path("/proc/bus/input/devices").read_text().split("\n\n")
    except OSError:
        return names
    for block in blocks:
        handlers = next((line for line in block.splitlines() if line.startswith("H: Handlers=")), "")
        if " js" in handlers or handlers.split("=", 1)[-1].startswith("js"):
            name = next((line.split("=", 1)[1].strip('"') for line in block.splitlines() if line.startswith("N: Name=")), "?")
            names.append(name)
    return names


def system_checks() -> list[Check]:
    results = []
    flags = game.cpu_flags()
    model = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                  if line.startswith("model name")), platform.processor() or "?") if Path("/proc/cpuinfo").exists() else "?"
    results.append(Check("CPU", "sse4_1" in flags,
                         f"{model}; SSE4.1 {'yes' if 'sse4_1' in flags else 'NO (required)'}, AVX2 {'yes' if 'avx2' in flags else 'no'}"))
    cores = os.cpu_count() or 0
    results.append(Check("Cores", cores >= 4 or None, f"{cores} logical cores"))
    mem_total = 0.0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                mem_total = int(line.split()[1]) / (1024 * 1024)
    except OSError:
        pass
    results.append(Check("RAM", mem_total >= 12 or (None if mem_total >= 8 else False),
                         f"{mem_total:.1f} GB total, {pipeline.memory_available_gb():.1f} GB free; "
                         f"the build will use {pipeline.default_jobs()} parallel jobs"))
    data = paths.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(data).free / 1e9
    results.append(Check("Disk", free >= 25 or (None if free >= 12 else False),
                         f"{free:.0f} GB free in {data} (the lift and build need about 15-25 GB)"))
    try:
        devices = vulkan_devices()
        if not devices:
            results.append(Check("Vulkan", False, "The Vulkan loader works, but there is no Vulkan driver or device"))
        for dev in devices:
            results.append(Check("Vulkan", dev["api_ok"],
                                 f"{dev['name']} ({dev['type']}), Vulkan {dev['api']}"
                                 + ("" if dev["api_ok"] else " - the new renderer needs Vulkan 1.3")))
    except OSError:
        results.append(Check("Vulkan", False, "No libvulkan.so.1 (install a Vulkan driver, e.g. mesa-vulkan-drivers)"))
    except Exception as exc:  # noqa: BLE001
        results.append(Check("Vulkan", False, f"Vulkan error: {exc}"))
    session = "Wayland" if os.environ.get("WAYLAND_DISPLAY") else ("X11" if os.environ.get("DISPLAY") else "none")
    if os.environ.get("GAMESCOPE_WAYLAND_DISPLAY") or os.environ.get("SteamGamepadUI"):
        session += " (Gamescope)"
    results.append(Check("Display", session != "none", f"Session: {session}"))
    pads = gamepads()
    results.append(Check("Controllers", True if pads else None, ", ".join(pads) if pads else "No controller found"))
    tc = paths.toolchain()
    results.append(Check("Compiler", Path(tc["cc"]).exists() or shutil.which(tc["cc"]) is not None,
                         f"{tc['cc']} ({'bundled' if tc['bundled'] else 'system'})"))
    for name in ("cmake", "ninja"):
        found = shutil.which(tc[name]) or (Path(tc[name]).exists() and tc[name])
        results.append(Check(name, bool(found), str(found or "not found")))
    return results


# --- the game ------------------------------------------------------------------

def boot_verdict(report: run.RunReport) -> Check:
    reached = report.reached
    if "steady" in reached:
        summary = report.fps_summary(skip_seconds=reached.get("first_frame", 0))
        fps = summary.get("avg", 0)
        activity = report.flip_activity()
        if activity.get("trailing_idle_s", 0) >= 10:
            return Check("Game boot", False, f"Flips stopped after {activity['last_active_s']:.1f} s; "
                         f"no flips for {activity['trailing_idle_s']:.1f} s. Visible boot not established.")
        if report.display_probes.keys() >= {"0", "1"} and not any(report.display_probes.values()):
            return Check("Game boot", False, f"{fps:.1f} flip fps, but both sampled display buffers report 0.0% nonzero bytes. Visible boot not established.")
        return Check("Game boot", None, f"{fps:.1f} flip fps; visible image/gameplay not verified (guest-buffer probes are not screenshots).")
    if "first_frame" in reached:
        return Check("Game boot", None, "Flips presented, but not steadily for 10 seconds; visible boot unverified")
    return Check("Game boot", False, f"Furthest stage: {report.furthest()}")


def write_summary(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def renderer_comparison(job: Job, settings: Settings, seconds: int) -> list[dict]:
    rows = []
    for renderer in ("vulkan", "legacy"):
        job.check_cancel()
        job.log(f"=== Renderer comparison: {renderer} ({seconds} s) ===")
        report = run.run_game(job, settings, seconds=seconds, renderer=renderer, kind=f"compare-{renderer}")
        summary = report.fps_summary(skip_seconds=report.reached.get("first_frame", 0) + 5)
        rows.append({"renderer": renderer, "route": report.route, "furthest": report.furthest(), **summary})
        job.log(f"{renderer}: {report.furthest()}, fps {summary}")
    return rows


# --- diagnostics -------------------------------------------------------------

def export_diagnostics(job: Job, settings: Settings, runs: int = 3) -> Path:
    """A zip with the last runs' logs and reports, the stamps and system facts.

    Never the lift, the build or any file of the game: logs only. Paths in them
    may contain the user name; the zip is local until the user shares it.
    """
    out_dir = paths.data_dir() / "diagnostics"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"divineblade-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        facts = {
            "launcher": __version__,
            "pin": pipeline.read_pin(),
            "status": pipeline.status(settings),
            "renderer": settings.renderer,
            "resolution": settings.resolution,
            "kernel": platform.release(),
            "os": _os_release(),
            "checks": [c.__dict__ for c in system_checks()],
        }
        zf.writestr("system.json", json.dumps(facts, indent=2, ensure_ascii=False))
        for stamp_file in (paths.work_dir() / "stamps").glob("*.json"):
            zf.write(stamp_file, f"stamps/{stamp_file.name}")
        build_log = paths.work_dir() / "build.log"
        if build_log.exists():
            zf.write(build_log, "build.log")
        run_dirs = sorted(paths.runs_dir().glob("*"), reverse=True)[:runs] if paths.runs_dir().exists() else []
        for run_dir in run_dirs:
            for name in ("game.log", "smoke.log", "report.json", "summary.json"):
                f = run_dir / name
                if f.exists():
                    zf.write(f, f"runs/{run_dir.name}/{name}")
        launcher_log = paths.data_dir() / "launcher.log"
        if launcher_log.exists():
            zf.write(launcher_log, "launcher.log")
    job.log(f"Diagnostics saved: {target}")
    return target


def _os_release() -> str:
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip('"')
    except OSError:
        pass
    return platform.platform()


TESTS = {
    "system": "System check (CPU, RAM, disk, Vulkan, controllers)",
    "smoke-null": "Runtime smoke test without a display",
    "smoke-vulkan": "Runtime smoke test on the Vulkan renderer (opens a window)",
    "boot": "Game boot test (set duration, boot stages and fps)",
    "compare": "Renderer comparison, Vulkan / Legacy",
}


# ps3recomp diagnostics the boot test turns on (docs/DIAGNOSTICS.md in ps3recomp).
BOOT_TRACE_ENV = {"LV2_ERRDBG": "1", "PS3_HLE_TRACE": "3000", "SPURS_KERN_WATCH": "1",
                  "SPU_IRQTRACE": "1", "SPURS_PM_TRACE": "1", "SPURS_PM_CLAIMLOG": "1"}


def run_test(job: Job, settings: Settings, name: str) -> list[Check]:
    if name == "system":
        return system_checks()
    if name in ("smoke-null", "smoke-vulkan"):
        renderer = name.split("-", 1)[1]
        report = run.run_smoke(job, settings, renderer)
        ok = bool(report.reached.get("pass")) and report.exit_code == 0
        detail = f"route {report.route or '?'}, exit {report.exit_code}, log {report.log_path}"
        return [Check(TESTS[name], ok, detail)]
    if name == "boot":
        # Every thread's guest call chain, a few times during the test: where the game waits when it stops
        # making progress (port/hs_port.cpp, DIVINEBLADE_STACKS). Also every failing lv2 syscall (deduped)
        # and the first library calls with their arguments and callers: what the game asks for before it stalls.
        # And once, what the first screen is made of in memory (DIVINEBLADE_PROBE), and 4 s of every thread's
        # sampled call chains (DIVINEBLADE_PROFILE): what the main loop does each frame while it waits.
        period = max(5, settings.test_seconds // 8)
        report = run.run_game(job, settings, seconds=settings.test_seconds, kind="boot-test",
                              extra_env=BOOT_TRACE_ENV | {"DIVINEBLADE_STACKS": str(period),
                                                          "DIVINEBLADE_PROBE": str(max(5, min(20, settings.test_seconds // 2))),
                                                          "DIVINEBLADE_PROFILE": str(max(5, min(25, settings.test_seconds // 2)))})
        checks = [boot_verdict(report)]
        summary = report.fps_summary(skip_seconds=report.reached.get("first_frame", 0) + 5)
        if summary:
            checks.append(Check("Flip FPS (not gameplay)", None,
                                f"average {summary['avg']:.1f}, median {summary['median']:.1f}, "
                                f"1% low {summary['low_1pct']:.1f}, range {summary['min']:.0f}-{summary['max']:.0f}"))
        for key, label, _ in run.MILESTONES:
            if key in report.reached:
                checks.append(Check(label, True, f"after {report.reached[key]} s"))
        if report.spu_misses:
            checks.append(Check("Unlifted SPU programs", None,
                                f"{len(report.spu_misses)} distinct, saved to {paths.data_dir() / 'spu_misses'}"))
        for line, count in list(report.problems.items())[:10]:
            checks.append(Check("Log warning", None, f"{count}x {line}"))
        write_summary(report.log_path.parent / "summary.json", [c.__dict__ for c in checks])
        return checks
    if name == "compare":
        rows = renderer_comparison(job, settings, settings.test_seconds)
        return [Check(f"Renderer {r['renderer']}", "avg" in r,
                      f"{r['furthest']}; average {r.get('avg', 0):.1f} fps, 1% {r.get('low_1pct', 0):.1f}") for r in rows]
    raise StepFailed(f"Unknown test: {name}")
