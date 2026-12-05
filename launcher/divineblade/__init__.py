"""DivineBlade launcher: set up, build, run, test and update the Heavenly Sword port."""
from pathlib import Path


def _read_version() -> str:
    from . import paths

    try:
        return (paths.source_root() / "VERSION").read_text().strip()
    except OSError:
        return "0.0.0"


__version__ = _read_version()
