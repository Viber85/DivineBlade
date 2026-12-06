"""Starting the game (or the smoke title) and reading its log as it runs."""
from __future__ import annotations

import os
import re
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import game, paths, pipeline
from .jobs import Job, StepFailed
from .settings import Settings

# Boot milestones, in the order a healthy boot reaches them. Each is the first
# log line matching its pattern.
MILESTONES = [
    ("runner", "DivineBlade started", re.compile(r"^\[divineblade\] version")),
    ("elf", "EBOOT loaded", re.compile(r"^\[boot\] VFS root")),
    ("renderer", "Renderer started", re.compile(r"^\[rsx_out\] route|^\[rsx\] .*backend init OK")),
    ("guest", "Game main thread running", re.compile(r"^\[boot\] MAIN guest thread")),
    ("bootcheck", "Game checked its disc (cellGame BootCheck)", re.compile(r"^\[cellGame\] BootCheck")),
    ("first_frame", "First flip presented (visibility unverified)", None),
    ("steady", "Flips presented for 10 s (visibility unverified)", None),
]
STATS = re.compile(
    r"^\[divineblade-stats\] t=(?P<t>[\d.]+) flips=(?P<flips>\d+) presented=(?P<presented>\d+) "
    r"fps=(?P<fps>[\d.]+) present_fps=(?P<pfps>[\d.]+)"
)
PROBLEMS = re.compile(
    r"(unimplemented|not implemented|unknown nid|segmentation|access violation|\[crash\]|fatal|abort)", re.I
)
ROUTE = re.compile(r"^\[rsx_out\] route (\S+)")
DISPLAY_PROBE = re.compile(r"^\[probe\]\s+display buffer ([01])\s+.*?nonzero=([\d.]+)%")
# An SPU program the lift does not cover yet; the runtime dumps it (SPU_DUMP_MISS).
SPU_MISS = re.compile(r"(?:dispatch MISS |PM NOT LIFTED \()fp=(0x[0-9A-Fa-f]+) size=(\d+)")


@dataclass
class RunReport:
    log_path: Path
    reached: dict = field(default_factory=dict)  # milestone -> seconds after start
    fps: list = field(default_factory=list)  # (t, fps) per second
    problems: dict = field(default_factory=dict)  # first 200 chars of a line -> count
    route: str = ""
    spu_misses: dict = field(default_factory=dict)  # fingerprint -> size
    exit_code: int | None = None
    duration: float = 0.0
    display_probes: dict = field(default_factory=dict)  # fixed guest-memory samples; not a screenshot

    def furthest(self) -> str:
        last = "none"
        for key, label, _ in MILESTONES:
            if key in self.reached:
                last = label
        return last

    def fps_summary(self, skip_seconds: float = 0.0) -> dict:
        values = [f for t, f in self.fps if t >= skip_seconds and f > 0]
        if not values:
            return {}
        ordered = sorted(values)
        return {
            "avg": statistics.fmean(values),
            "median": statistics.median(values),
            "low_1pct": ordered[max(0, int(len(ordered) * 0.01) - 1)],
            "min": ordered[0],
            "max": ordered[-1],
            "seconds": len(values),
        }

    def flip_activity(self) -> dict:
        if not self.fps:
            return {}
        last = max((t for t, f in self.fps if f > 0), default=0.0)
        return {"samples": len(self.fps),
                "active_samples": sum(f > 0 for _, f in self.fps),
                "zero_samples": sum(f == 0 for _, f in self.fps),
                "last_active_s": last,
                "trailing_idle_s": round(max(0.0, self.fps[-1][0] - last), 1)}

    def to_dict(self) -> dict:
        return {
            "log": str(self.log_path),
            "reached": self.reached,
            "furthest": self.furthest(),
            "route": self.route,
            "exit_code": self.exit_code,
            "duration": round(self.duration, 1),
            "fps": self.fps_summary(),
            "flip_activity": self.flip_activity(),
            "spu_misses": self.spu_misses,
            "display_probes": self.display_probes,
            "problems": dict(sorted(self.problems.items(), key=lambda kv: -kv[1])[:30]),
        }


class LogWatcher:
    def __init__(self, report: RunReport, on_event=None):
        self.report = report
        self.start = time.monotonic()
        self.on_event = on_event or (lambda kind, value: None)
        self._steady = 0

    def _reach(self, key: str) -> None:
        if key not in self.report.reached:
            self.report.reached[key] = round(time.monotonic() - self.start, 1)
            label = next(label for k, label, _ in MILESTONES if k == key)
            self.on_event("milestone", label)

    def __call__(self, line: str) -> None:
        for key, _label, pattern in MILESTONES:
            if pattern and key not in self.report.reached and pattern.search(line):
                self._reach(key)
        m = ROUTE.search(line)
        if m and not self.report.route:
            self.report.route = m.group(1)
        m = DISPLAY_PROBE.search(line)
        if m:
            self.report.display_probes[m.group(1)] = float(m.group(2))
        m = STATS.search(line)
        if m:
            t, fps, flips = float(m.group("t")), float(m.group("fps")), int(m.group("flips"))
            self.report.fps.append((t, fps))
            self.on_event("fps", fps)
            if int(m.group("presented")) > 0 and flips > 0:
                self._reach("first_frame")
            self._steady = self._steady + 1 if fps > 0 and float(m.group("pfps")) > 0 else 0
            if self._steady >= 10:
                self._reach("steady")
            return
        m = SPU_MISS.search(line)
        if m:
            if m.group(1) not in self.report.spu_misses:
                self.report.spu_misses[m.group(1)] = int(m.group(2))
                self.on_event("spu_miss", m.group(1))
            return
        if PROBLEMS.search(line):
            key = line.strip()[:200]
            self.report.problems[key] = self.report.problems.get(key, 0) + 1


def game_env(settings: Settings, renderer: str | None = None, stats: bool = True) -> dict:
    env = dict(os.environ)
    width, height = settings.size()
    env.update({
        "RSX_BACKEND": renderer or settings.renderer,
        "RSX_W": str(width),
        "RSX_H": str(height),
        "PS3_TITLE": f"{game.TITLE} (DivineBlade)",
        "RSX_STATE_DIR": str(paths.data_dir() / "state"),
        "DIVINEBLADE_STATS": "1" if stats else "0",
        "DIVINEBLADE_FULLSCREEN": "1" if settings.fullscreen else "0",
    })
    if settings.game_root:
        env["PS3_VFS_ROOT"] = settings.game_root
    env["PS3_HDD0_ROOT"] = str(prepare_hdd0(settings))
    libdir = paths.runtime_lib_dir()
    if libdir:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, [str(libdir), env.get("LD_LIBRARY_PATH", "")]))
    # The AppImage's own Python must not leak into the game's environment.
    for key in ("PYTHONHOME", "PYTHONPATH"):
        env.pop(key, None)
    # Unlifted SPU programs are saved here, for the next lift to pick up.
    (paths.data_dir() / "spu_misses").mkdir(parents=True, exist_ok=True)
    env.setdefault("SPU_DUMP_MISS", str(paths.data_dir() / "spu_misses"))
    env.update(settings.extra_env_dict())
    (paths.data_dir() / "state").mkdir(parents=True, exist_ok=True)
    return env


def prepare_hdd0(settings: Settings) -> Path:
    """DivineBlade's own /dev_hdd0: saves and system data live here, and
    game/BCES00078 links to the installed 1.10 update the player chose."""
    hdd0 = paths.data_dir() / "hdd0"
    (hdd0 / "game").mkdir(parents=True, exist_ok=True)
    (hdd0 / "home" / "00000001" / "savedata").mkdir(parents=True, exist_ok=True)
    link = hdd0 / "game" / game.TITLE_ID
    want = Path(settings.update_dir) if settings.update_dir else None
    if link.is_symlink() and (not want or Path(os.readlink(link)) != want):
        link.unlink()
    if want and want.is_dir() and not link.exists():
        link.symlink_to(want, target_is_directory=True)
    return hdd0


def new_run_dir(kind: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = paths.runs_dir() / f"{stamp}-{kind}"
    path.mkdir(parents=True, exist_ok=True)
    return path


class RoutineTraceSampler:
    """Bound repetitive event/wait output without dropping other diagnostics."""
    def __init__(self, full=False):
        self.full = full
        self.counts = {}
        self.omitted = 0

    def keep(self, line):
        if self.full:
            return True
        # Match complete routine lines only; interleaved errors are retained.
        patterns = (
            ("event-send", r"\[evt\] port_send\(port=\d+ data=0x[0-9A-Fa-f]+/0x[0-9A-Fa-f]+/0x[0-9A-Fa-f]+\)"),
            ("event-route", r"\[evt\] port_send\(port=\d+\) -> queue id=\d+ \(source=0x[0-9A-Fa-f]+\)"),
            ("event-wait", r"\[WAIT\] event_queue_receive\(q=\d+ timeout=\d+\) tid=\d+ cia=0x[0-9A-Fa-f]+ lr=0x[0-9A-Fa-f]+"),
        )
        for key, pattern in patterns:
            if re.fullmatch(pattern, line):
                n = self.counts.get(key, 0) + 1
                self.counts[key] = n
                keep = n <= 64 or n % 256 == 0
                self.omitted += not keep
                return keep
        return True


def run_game(
    job: Job,
    settings: Settings,
    seconds: float | None = None,
    renderer: str | None = None,
    kind: str = "play",
    on_event=None,
    extra_env: dict | None = None,
) -> RunReport:
    """Start the built game. seconds: stop it after that long (a test); None: until it exits."""
    exe = pipeline.executable()
    if not exe.exists():
        raise StepFailed("The game is not built yet (Build tab).")
    if not settings.eboot_elf or not Path(settings.eboot_elf).is_file():
        raise StepFailed("No EBOOT.ELF chosen (Game tab).")
    run_dir = new_run_dir(kind)
    report = RunReport(log_path=run_dir / "game.log")
    watcher = LogWatcher(report, on_event)
    env = game_env(settings, renderer)
    # Never apply this game's memory profile to the synthetic smoke ELF or
    # an unverified game revision unless explicitly requested in extra_env.
    elf = game.inspect_elf(Path(settings.eboot_elf))
    env.setdefault("DIVINEBLADE_HS_MEMORY", "1" if elf.known else "0")
    env.setdefault("DIVINEBLADE_HS_SPU", "1" if elf.known else "0")
    env.update(extra_env or {})
    start = time.monotonic()
    job.log(f"Starting the game ({env['RSX_BACKEND']}, {env['RSX_W']}x{env['RSX_H']}), log: {report.log_path}")
    sampler = RoutineTraceSampler(full=env.get("DIVINEBLADE_FULL_LOG") == "1")
    with open(report.log_path, "w", encoding="utf-8", errors="replace") as log:
        def on_line(line: str) -> None:
            if sampler.keep(line):
                log.write(line + "\n")
            watcher(line)

        report.exit_code = job.run(
            [exe, settings.eboot_elf], cwd=run_dir, env=env, on_line=on_line, timeout=seconds, check=False, quiet=True
        )
        log.write(f"[trace-sampling] omitted={sampler.omitted} counts={sampler.counts}\n")
    report.duration = time.monotonic() - start
    payload = report.to_dict()
    payload["routine_trace"] = {"omitted": sampler.omitted, "counts": sampler.counts,
                                "full": sampler.full}
    (run_dir / "report.json").write_text(__import__("json").dumps(payload, indent=2))
    return report


def smoke_binary() -> tuple[Path, Path] | None:
    """The port built against ps3recomp's synthetic smoke title (shipped in the AppImage)."""
    root = paths.appdir()
    if root:
        exe, elf = root / "smoke" / "divineblade-smoke", root / "smoke" / "smoke.elf"
        if exe.exists() and elf.exists():
            return exe, elf
    return None


def run_smoke(job: Job, settings: Settings, renderer: str) -> RunReport:
    found = smoke_binary()
    if not found:
        raise StepFailed("The smoke program is not in this package (it ships with the AppImage).")
    exe, elf = found
    run_dir = new_run_dir(f"smoke-{renderer}")
    report = RunReport(log_path=run_dir / "smoke.log")
    env = game_env(settings, renderer, stats=False)
    env.pop("PS3_VFS_ROOT", None)
    env["DIVINEBLADE_FULLSCREEN"] = "0"
    env["DIVINEBLADE_HS_MEMORY"] = "0"
    env["DIVINEBLADE_HS_SPU"] = "0"
    lines = []
    with open(report.log_path, "w") as log:
        def on_line(line: str) -> None:
            log.write(line + "\n")
            lines.append(line)
            m = ROUTE.search(line)
            if m and not report.route:
                report.route = m.group(1)

        report.exit_code = job.run([exe, elf], cwd=run_dir, env=env, on_line=on_line, timeout=60, check=False, quiet=True)
    report.reached["pass"] = any("[smoke] PASS" in line for line in lines)
    return report
