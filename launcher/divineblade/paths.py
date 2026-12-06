"""Where everything lives.

Two layouts, one API:

* AppImage: ``$APPDIR`` holds the read-only payload (this launcher, the port
  sources, the pinned ps3recomp sources, the prebuilt runtime and the
  toolchain). ``$APPIMAGE`` is the file the user started, which the updater
  replaces.
* Developer checkout: the repository is the source root, ps3recomp is a clone
  at the pin, and the system's compiler is used.

Everything made from the player's copy of the game goes in the data folder
(``$XDG_DATA_HOME/DivineBlade``), never next to the sources.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

APP_NAME = "DivineBlade"


def appdir() -> Path | None:
    """The AppImage's payload, through a stable path (see stable_appdir)."""
    value = os.environ.get("APPDIR")
    return stable_appdir(Path(value)) if value else None


def stable_link(name: str, real: Path) -> Path:
    """``data_dir()/name``, a symlink to ``real`` (made or moved atomically); ``real`` itself if no link can be made."""
    link = data_dir() / name
    try:
        if link.is_symlink() and os.readlink(link) == str(real):
            return link
        link.parent.mkdir(parents=True, exist_ok=True)
        tmp = link.with_name(f".{name}.{os.getpid()}")
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        tmp.symlink_to(real, target_is_directory=True)
        os.replace(tmp, link)
        return link
    except OSError:
        return real


def stable_appdir(real: Path) -> Path:
    """A mounted AppImage lives at a new /tmp/.mount_XXXX on every start. The
    build records the paths it was configured with (CMake's source directory,
    the compiler, every header), so a moving payload breaks the configured
    build and makes ninja rebuild everything. The data folder's ``appimage``
    link points at the payload of the running launcher, and every path the
    build sees goes through it."""
    return stable_link("appimage", real)


def stable(path) -> str:
    """A path inside the payload, through the stable link; any other path unchanged."""
    real = os.environ.get("APPDIR")
    text = str(path)
    if real and (text == real or text.startswith(real.rstrip("/") + "/")):
        return str(stable_appdir(Path(real))) + text[len(real.rstrip("/")):]
    return text


def appimage_file() -> Path | None:
    value = os.environ.get("APPIMAGE")
    return Path(value) if value else None


def bundled_app() -> Path | None:
    """The app files (VERSION, BASE_ID, port/, launcher/) the AppImage was built with."""
    root = appdir()
    return root / "app" if root and (root / "app" / "VERSION").exists() else None


def app_update_dir() -> Path:
    """Where a small update keeps its newer app files (updater.py): AppRun starts the launcher from here when
    they belong to the running AppImage's base and are newer than its own."""
    return data_dir() / "app"


def active_app() -> Path | None:
    """The app files this launcher runs from, as AppRun chose them (DIVINEBLADE_APP_ROOT), else the bundled ones."""
    chosen = os.environ.get("DIVINEBLADE_APP_ROOT")
    if chosen and (Path(chosen) / "VERSION").exists():
        return Path(chosen)
    return bundled_app()


def running_app_update() -> bool:
    chosen = active_app()
    return bool(chosen and chosen.resolve() == app_update_dir().resolve())


def source_root() -> Path:
    """The directory holding VERSION, ps3recomp.pin, port/ and launcher/. In the AppImage, through the data
    folder's ``source`` link: the build's recorded paths stay the same whether the bundled app files or a small
    update's are in use, so switching between them rebuilds only what changed."""
    chosen = active_app()
    if chosen:
        return stable_link("source", Path(stable(chosen)))
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    override = os.environ.get("DIVINEBLADE_DATA")
    if override:
        return Path(override)
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME


def work_dir() -> Path:
    return data_dir() / "work"


def runs_dir() -> Path:
    return data_dir() / "runs"


def settings_file() -> Path:
    return data_dir() / "settings.json"


def port_dir() -> Path:
    return source_root() / "port"


def ps3recomp_dir() -> Path:
    """The pinned ps3recomp sources: shipped in the AppImage, cloned in a checkout."""
    root = appdir()
    if root and (root / "ps3recomp").is_dir():
        return root / "ps3recomp"
    override = os.environ.get("DIVINEBLADE_PS3RECOMP")
    if override:
        return Path(override)
    return data_dir() / "ps3recomp"


def runtime_build_dir() -> Path | None:
    """The prebuilt runtime (libps3recomp_runtime.a), or None to build it from source."""
    root = appdir()
    if root and (root / "runtime" / "libps3recomp_runtime.a").exists():
        return root / "runtime"
    override = os.environ.get("DIVINEBLADE_RUNTIME")
    return Path(override) if override else None


def runtime_lib_dir() -> Path | None:
    """Shared libraries shipped beside the runtime (vkd3d)."""
    root = appdir()
    if root and (root / "runtime" / "lib").is_dir():
        return root / "runtime" / "lib"
    return None


def bundled_cmake() -> str:
    """The cmake binary from the bundled Python's cmake package. Its bin/cmake
    wrapper script names the CI's Python in its shebang, so it cannot be used
    once the AppImage is mounted elsewhere; the real binary can."""
    try:
        import cmake  # type: ignore

        binary = Path(cmake.CMAKE_BIN_DIR) / "cmake"
        if binary.exists():
            return stable(binary)
    except ImportError:
        pass
    return shutil.which("cmake") or "cmake"


def bundled_ninja() -> str:
    try:
        import ninja  # type: ignore

        binary = Path(ninja.BIN_DIR) / "ninja"
        if binary.exists():
            return stable(binary)
    except ImportError:
        pass
    return shutil.which("ninja") or "ninja"


def toolchain() -> dict:
    """The compilers and build tools to use, and the flags that go with them.

    In the AppImage: the bundled LLVM with its sysroot and libc++, the same
    toolchain CI built the runtime with. Elsewhere: clang (or the C/C++
    compiler from CC/CXX) and whatever cmake and ninja are on PATH.
    """
    root = appdir()
    if root and (root / "toolchain" / "llvm" / "bin" / "clang").exists():
        llvm = root / "toolchain" / "llvm"
        sysroot = root / "toolchain" / "sysroot"
        common = f"--sysroot={sysroot}"
        return {
            "cc": str(llvm / "bin" / "clang"),
            "cxx": str(llvm / "bin" / "clang++"),
            "cmake": bundled_cmake(),
            "ninja": bundled_ninja(),
            "cflags": common,
            "cxxflags": f"{common} -stdlib=libc++",
            "ldflags": (
                f"{common} -fuse-ld=lld -stdlib=libc++ -static-libstdc++ -rtlib=libgcc -unwindlib=libgcc "
                "-static-libgcc -Wl,-Bstatic -lc++abi -Wl,-Bdynamic"
            ),
            "bundled": True,
        }
    return {
        "cc": os.environ.get("CC") or shutil.which("clang") or "cc",
        "cxx": os.environ.get("CXX") or shutil.which("clang++") or "c++",
        "cmake": shutil.which("cmake") or "cmake",
        "ninja": shutil.which("ninja") or "ninja",
        "cflags": os.environ.get("CFLAGS", ""),
        "cxxflags": os.environ.get("CXXFLAGS", ""),
        "ldflags": os.environ.get("LDFLAGS", ""),
        "bundled": False,
    }


def python() -> str:
    """The Python that runs ps3recomp's tools: this one (the AppImage's has their packages)."""
    import sys

    return stable(sys.executable)
