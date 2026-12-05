"""The player's choices, kept in the data folder as JSON."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields

from . import paths

RENDERERS = {
    "vulkan": "Vulkan (novi renderer, preporučeno)",
    "legacy": "Legacy (stari renderer preko vkd3d, rezerva)",
    "null": "Null (bez slike, samo za testove)",
}
RESOLUTIONS = ["1280x720", "1280x800", "1600x900", "1920x1080", "1920x1200", "2560x1440"]
CHANNELS = {"stable": "Stabilna izdanja", "prerelease": "Testna izdanja (pre-release)"}


@dataclass
class Settings:
    game_root: str = ""
    eboot_elf: str = ""
    update_dir: str = ""  # the installed 1.10 update: …/dev_hdd0/game/BCES00078
    renderer: str = "vulkan"
    resolution: str = "1280x800"
    fullscreen: bool = True
    build_jobs: int = 0  # 0: decided from memory and cores
    optimize: str = "O1"  # the lifted code's optimization level
    shadow_stack: bool = True
    update_channel: str = "stable"
    check_updates_on_start: bool = True
    test_seconds: int = 120
    extra_env: str = ""  # KEY=VALUE lines passed to the game, for experiments

    @classmethod
    def load(cls) -> "Settings":
        try:
            raw = json.loads(paths.settings_file().read_text())
        except (OSError, ValueError):
            raw = {}
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self) -> None:
        target = paths.settings_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2))
        os.replace(tmp, target)

    def size(self) -> tuple[int, int]:
        try:
            w, h = self.resolution.lower().split("x")
            return int(w), int(h)
        except ValueError:
            return 1280, 800

    def extra_env_dict(self) -> dict[str, str]:
        result = {}
        for line in self.extra_env.splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                result[key.strip()] = value.strip()
        return result
