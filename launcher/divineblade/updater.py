"""Self-update of the AppImage from the repository's GitHub releases.

A release carries two assets: DivineBlade-x86_64.AppImage and
DivineBlade-x86_64.AppImage.sha256. The new file is downloaded next to the
running one, checked against the published SHA-256, made executable and swapped
in atomically; the old one is kept as <name>.previous for a one-click rollback.
After the swap the launcher restarts itself from the new file.

What an update means for the game build is decided separately: each pipeline
step compares the inputs it was built with (pinned runtime, lifter options,
port sources) and only the steps whose inputs changed run again.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__, paths

REPO = os.environ.get("DIVINEBLADE_REPO", "Viber85/DivineBlade")
ASSET = "DivineBlade-x86_64.AppImage"
API = "https://api.github.com"


class UpdateError(Exception):
    pass


@dataclass
class Release:
    version: str
    tag: str
    notes: str
    prerelease: bool
    url: str
    sha_url: str
    size: int


def parse_version(text: str) -> tuple:
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(?:-?(.*))?$", text.strip())
    if not m:
        return (0, 0, 0, 0, "")
    major, minor, patch, pre = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or ""
    # A final release sorts after its pre-releases: 0.2.0-rc1 < 0.2.0.
    return (major, minor, patch, 0 if pre else 1, pre)


def _get(url: str, timeout: float = 20):
    request = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "DivineBlade-launcher",
    })
    return urllib.request.urlopen(request, timeout=timeout)


def releases(include_prerelease: bool) -> list[Release]:
    try:
        with _get(f"{API}/repos/{REPO}/releases?per_page=30") as response:
            data = json.load(response)
    except OSError as exc:
        raise UpdateError(f"GitHub is not reachable: {exc}") from exc
    found = []
    for rel in data:
        if rel.get("draft") or (rel.get("prerelease") and not include_prerelease):
            continue
        assets = {a["name"]: a for a in rel.get("assets", [])}
        if ASSET not in assets or ASSET + ".sha256" not in assets:
            continue
        found.append(Release(
            version=rel["tag_name"].lstrip("v"),
            tag=rel["tag_name"],
            notes=rel.get("body") or "",
            prerelease=bool(rel.get("prerelease")),
            url=assets[ASSET]["browser_download_url"],
            sha_url=assets[ASSET + ".sha256"]["browser_download_url"],
            size=int(assets[ASSET].get("size", 0)),
        ))
    found.sort(key=lambda r: parse_version(r.version), reverse=True)
    return found


def check(channel: str = "stable") -> Release | None:
    """The newest release newer than this launcher, or None."""
    candidates = releases(include_prerelease=channel == "prerelease")
    if candidates and parse_version(candidates[0].version) > parse_version(__version__):
        return candidates[0]
    return None


def can_self_update() -> bool:
    target = paths.appimage_file()
    return bool(target and target.exists() and os.access(target.parent, os.W_OK))


def install(release: Release, progress=lambda fraction, text: None) -> Path:
    target = paths.appimage_file()
    if not target or not target.exists():
        raise UpdateError("The launcher is not running from an AppImage; update the git checkout (git pull).")
    if not os.access(target.parent, os.W_OK):
        raise UpdateError(f"No write permission in {target.parent}")
    with _get(release.sha_url) as response:
        expected = response.read().decode().split()[0].lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateError("The release has an invalid .sha256 file")
    part = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    done = 0
    with _get(release.url, timeout=60) as response, open(part, "wb") as out:
        total = int(response.headers.get("Content-Length") or release.size or 0)
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            out.write(block)
            digest.update(block)
            done += len(block)
            if total:
                progress(done / total, f"Downloading {done >> 20}/{total >> 20} MB")
    if digest.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise UpdateError("The downloaded file's SHA-256 does not match the release; nothing was changed")
    part.chmod(part.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    previous = target.with_name(target.name + ".previous")
    os.replace(target, previous)
    os.replace(part, target)
    progress(1.0, f"Updated to {release.version}")
    return target


def rollback() -> Path:
    target = paths.appimage_file()
    if not target:
        raise UpdateError("The launcher is not running from an AppImage")
    previous = target.with_name(target.name + ".previous")
    if not previous.exists():
        raise UpdateError("There is no previous version to roll back to")
    swap = target.with_name(target.name + ".swap")
    os.replace(target, swap)
    os.replace(previous, target)
    os.replace(swap, previous)
    return target


def restart() -> None:
    """Replace this process with the (new) AppImage."""
    target = paths.appimage_file()
    if target:
        env = {k: v for k, v in os.environ.items() if k not in ("APPDIR", "APPIMAGE", "ARGV0", "OWD")}
        os.execve(str(target), [str(target)], env)
