"""Self-update from the repository's GitHub releases.

Two kinds of update:

* Small (app files only). Most releases change only the launcher and the port's
  sources; the toolchain, Python and the prebuilt runtime, nearly all of the
  AppImage's size, stay the same. Every AppImage records the id of that base
  (app/BASE_ID, packaging/base_id.py), and every release also carries its app
  files as DivineBlade-app.tar.gz, described by DivineBlade-app.json (version,
  base id, SHA-256). When a newer release has the running AppImage's base, only
  the archive is downloaded and unpacked into the data folder's ``app``; AppRun
  starts the launcher from there while it is newer than the AppImage's own and
  belongs to its base. The one before is kept as ``app.previous``.
* Full. Otherwise DivineBlade-x86_64.AppImage is downloaded next to the running
  one, checked against DivineBlade-x86_64.AppImage.sha256, made executable and
  swapped in atomically; the old one is kept as <name>.previous.

Either way the launcher restarts itself afterwards, and Roll back undoes the
last update.

What an update means for the game build is decided separately: each pipeline
step compares the inputs it was built with (pinned runtime, lifter options,
port sources) and only the steps whose inputs changed run again.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tarfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import __version__, paths

REPO = os.environ.get("DIVINEBLADE_REPO", "Viber85/DivineBlade")
ASSET = "DivineBlade-x86_64.AppImage"
APP_ASSET = "DivineBlade-app.tar.gz"
APP_META = "DivineBlade-app.json"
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
    app_url: str = ""
    app_meta_url: str = ""
    summary: str = ""  # what installing it downloads (describe), filled in by check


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
            app_url=assets.get(APP_ASSET, {}).get("browser_download_url", ""),
            app_meta_url=assets.get(APP_META, {}).get("browser_download_url", ""),
        ))
    found.sort(key=lambda r: parse_version(r.version), reverse=True)
    return found


def check(channel: str = "stable") -> Release | None:
    """The newest release newer than this launcher, or None."""
    candidates = releases(include_prerelease=channel == "prerelease")
    if candidates and parse_version(candidates[0].version) > parse_version(__version__):
        candidates[0].summary = describe(candidates[0])
        return candidates[0]
    return None


def can_self_update() -> bool:
    target = paths.appimage_file()
    return bool(target and target.exists())


def base_id() -> str:
    """The id of the running AppImage's toolchain, Python and runtime ('' outside an AppImage)."""
    app = paths.bundled_app()
    try:
        return (app / "BASE_ID").read_text().strip() if app else ""
    except OSError:
        return ""


def app_meta(release: Release) -> dict | None:
    """The release's app-files description, when a small update can install it on this AppImage."""
    if not release.app_url or not release.app_meta_url or not base_id():
        return None
    try:
        with _get(release.app_meta_url) as response:
            meta = json.load(response)
    except (OSError, ValueError):
        return None
    if meta.get("base_id") != base_id() or meta.get("version") != release.version:
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", str(meta.get("sha256", ""))):
        return None
    return meta


def describe(release: Release) -> str:
    """One line on what installing the release downloads."""
    meta = app_meta(release)
    if meta:
        return f"Small update: {max(1, int(meta.get('size', 0)) >> 10)} KB (launcher and port sources only)"
    return f"Full update: the AppImage, {release.size >> 20} MB (the toolchain or runtime changed)"


def install(release: Release, progress=lambda fraction, text: None) -> Path:
    meta = app_meta(release)
    if meta:
        part = paths.data_dir() / f".{APP_ASSET}.part"
        part.parent.mkdir(parents=True, exist_ok=True)
        _download(release.app_url, part, meta["sha256"], int(meta.get("size", 0)), progress)
        try:
            install_app_archive(part)
        finally:
            part.unlink(missing_ok=True)
        progress(1.0, f"Updated to {release.version} (small update)")
        return paths.app_update_dir()
    return install_appimage(release, progress)


def _download(url: str, dest: Path, expected: str, size: int, progress) -> None:
    digest = hashlib.sha256()
    done = 0
    with _get(url, timeout=60) as response, open(dest, "wb") as out:
        total = int(response.headers.get("Content-Length") or size or 0)
        while True:
            block = response.read(1 << 20)
            if not block:
                break
            out.write(block)
            digest.update(block)
            done += len(block)
            if total:
                unit, shift = ("MB", 20) if total >= 10 << 20 else ("KB", 10)
                progress(done / total, f"Downloading {done >> shift}/{total >> shift} {unit}")
    if digest.hexdigest() != expected:
        dest.unlink(missing_ok=True)
        raise UpdateError("The downloaded file's SHA-256 does not match the release; nothing was changed")


def install_app_archive(archive: Path) -> Path:
    """Unpack app files (a DivineBlade-app.tar.gz) as the data folder's ``app``, keeping the one before as
    ``app.previous``. Refused unless they belong to the running AppImage's base and are newer than its own."""
    bundled = paths.bundled_app()
    if not bundled:
        raise UpdateError("A small update needs the AppImage (it runs on the AppImage's toolchain and runtime)")
    target = paths.app_update_dir()
    new = target.with_name(".app-new")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(new, filter="data")
        version = (new / "VERSION").read_text().strip()
        if (new / "BASE_ID").read_text().strip() != base_id():
            raise UpdateError("These app files are for another AppImage base: install the full update")
        if parse_version(version) <= parse_version((bundled / "VERSION").read_text()):
            raise UpdateError(f"Version {version} is not newer than the AppImage's own")
        if not (new / "launcher" / "divineblade" / "__main__.py").exists() or not (new / "port").is_dir():
            raise UpdateError("The archive is not DivineBlade's app files")
    except (OSError, tarfile.TarError, UpdateError) as exc:
        shutil.rmtree(new, ignore_errors=True)
        raise exc if isinstance(exc, UpdateError) else UpdateError(f"Unpacking the update failed: {exc}") from exc
    # Newer than every build output made from the files before, so the build sees what changed.
    now = time.time()
    for path in new.rglob("*"):
        os.utime(path, (now, now), follow_symlinks=False)
    previous = target.with_name("app.previous")
    if target.exists():
        shutil.rmtree(previous, ignore_errors=True)
        os.replace(target, previous)
    os.replace(new, target)
    return target


def app_update_applies() -> bool:
    """The data folder holds a small update made for the running AppImage's base."""
    try:
        return bool(base_id()) and (paths.app_update_dir() / "BASE_ID").read_text().strip() == base_id()
    except OSError:
        return False


def disable_app_update(reason: str) -> bool:
    """Make AppRun start the AppImage's own app files again (after the updated ones failed to start)."""
    target = paths.app_update_dir()
    if not (target / "VERSION").exists():
        return False
    (target / "DISABLED").write_text(reason)
    return True


def install_appimage(release: Release, progress=lambda fraction, text: None) -> Path:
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
    _download(release.url, part, expected, release.size, progress)
    part.chmod(part.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    previous = target.with_name(target.name + ".previous")
    os.replace(target, previous)
    os.replace(part, target)
    progress(1.0, f"Updated to {release.version}")
    return target


def rollback() -> Path:
    """Undo the last update: a small one if this AppImage has one, else the AppImage's."""
    if app_update_applies():
        target = paths.app_update_dir()
        previous = target.with_name("app.previous")
        swap = target.with_name(".app-swap")
        shutil.rmtree(swap, ignore_errors=True)
        os.replace(target, swap)
        if previous.exists():
            os.replace(previous, target)
        os.replace(swap, previous)
        return target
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
