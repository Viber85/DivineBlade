"""Running external commands with a streamed log, cancellation and reuse stamps."""
from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Iterable

LogFn = Callable[[str], None]


class Cancelled(Exception):
    pass


class StepFailed(Exception):
    pass


class Job:
    """One long operation (lift, build, a test): its log and its cancel switch."""

    def __init__(self, log: LogFn | None = None, log_file: Path | None = None):
        self._log = log or (lambda line: print(line, flush=True))
        self.cancel_event = threading.Event()
        self.process: subprocess.Popen | None = None
        self.log_file = None
        if log_file:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            self.log_file = open(log_file, "a", encoding="utf-8", errors="replace")
        self.progress: Callable[[float, str], None] = lambda fraction, text: None

    def log(self, line: str) -> None:
        if self.log_file:
            self.log_file.write(line + "\n")
            self.log_file.flush()
        self._log(line)

    def cancel(self) -> None:
        self.cancel_event.set()
        proc = self.process
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass

    def check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()

    def run(
        self,
        cmd: list[str],
        cwd: Path | None = None,
        env: dict | None = None,
        on_line: Callable[[str], None] | None = None,
        timeout: float | None = None,
        check: bool = True,
        quiet: bool = False,
    ) -> int:
        """Run cmd, streaming its merged output to the log. Returns the exit status."""
        self.check_cancel()
        self.log("$ " + " ".join(str(c) for c in cmd))
        proc = subprocess.Popen(
            [str(c) for c in cmd],
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            bufsize=1,
            start_new_session=True,  # a cancel stops the whole process group
        )
        self.process = proc
        deadline = time.monotonic() + timeout if timeout else None
        timer = None
        if deadline:
            timer = threading.Timer(timeout, self._stop_for_timeout, args=(proc,))
            timer.daemon = True
            timer.start()
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                line = line.rstrip("\n")
                if not quiet:
                    self.log(line)
                elif self.log_file:
                    self.log_file.write(line + "\n")
                if on_line:
                    on_line(line)
            rc = proc.wait()
        finally:
            if timer:
                timer.cancel()
            if proc.stdout:
                proc.stdout.close()
            self.process = None
        if self.cancel_event.is_set():
            raise Cancelled()
        if check and rc != 0:
            raise StepFailed(f"{Path(str(cmd[0])).name} je završio s greškom (izlazni kod {rc})")
        return rc

    @staticmethod
    def _stop_for_timeout(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
                time.sleep(5)
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def close(self) -> None:
        if self.log_file:
            self.log_file.close()
            self.log_file = None


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


def tree_fingerprint(root: Path, patterns: Iterable[str] = ("**/*",)) -> str:
    """A cheap fingerprint of a source tree: names, sizes and modification times."""
    digest = hashlib.sha256()
    root = Path(root)
    files = sorted({p for pattern in patterns for p in root.glob(pattern) if p.is_file()})
    for path in files:
        stat = path.stat()
        digest.update(f"{path.relative_to(root)}:{stat.st_size}:{int(stat.st_mtime)}\n".encode())
    return digest.hexdigest()[:16]


class Stamp:
    """Records the inputs a step last succeeded with, so an unchanged step is reused."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def read(self) -> dict | None:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return None

    def matches(self, inputs: dict) -> bool:
        data = self.read()
        return bool(data) and data.get("inputs") == inputs

    def write(self, inputs: dict, **extra) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"inputs": inputs, "time": time.strftime("%Y-%m-%d %H:%M:%S"), **extra}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2))
        os.replace(tmp, self.path)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
