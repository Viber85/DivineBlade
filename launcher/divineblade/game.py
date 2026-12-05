"""The one game this port is for, and the checks on the player's copy of it."""
from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

# Heavenly Sword, European disc with the 1.10 update, decrypted EBOOT (RPCS3:
# Utilities > Decrypt PS3 Binaries). Only these facts about the game are in the
# repository: no game bytes.
TITLE = "Heavenly Sword"
TITLE_ID = "BCES00078"
APP_VER = "01.10"
ELF_SHA256 = "77f6024f89a7de4ab8e397209309a2f5df575b9b1731dc5f610e5223a3a19f15"
ENTRY_OPD = 0xEAFB38
ENTRY_CODE = 0x12F90
TOC = 0xF167E0
CODE_END = 0xE8FBF4  # end of the last executable section; above it is data

# The PPU lifter's flags for this game, kept in one place: lift stamps hash
# this dict, so changing it re-lifts.
LIFT_OPTIONS = {
    "chunk_lines": 150000,
    "code_end": CODE_END,
    "shadow_stack": True,  # backtraces while bringing the game up; DS_NO_SHADOW_STACK compiles it out
    "override_funcs": [],
    "insn_hooks": [],
}


# SPU programs the game keeps as raw code rather than as embedded SPU ELFs, so
# extract_spu_images.py does not find them. Each is wrapped as an SPU ELF at the
# local-store address it runs from and lifted with the rest; the runtime finds
# it by the FNV-1a-64 of these bytes, which is the fingerprint it logs when the
# program is missing. Facts about the 1.10 EBOOT, no game bytes.
SPU_RAW_IMAGES = [
    {
        # The SPURS policy module of the WWS job manager: AddWorkload(wid=0, pm=0x100b2480, size=11136).
        # Without it no SPU job runs and the game waits on a black screen.
        "name": "jobmanager_policy",
        "vaddr": 0x100B2480,
        "size": 11136,
        "ls": 0xA00,
        "fp": 0x6B514E2ED3D9A6C6,
    },
]


def fnv1a64(data: bytes) -> int:
    """runtime/spu/spu_workload.c's spu_workload_fingerprint. Its offset basis is 1469598103934665603
    (not FNV's standard 14695981039346656037): the value has to be ps3recomp's, not the standard's."""
    h = 1469598103934665603
    for byte in data:
        h = ((h ^ byte) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return h


def read_vaddr(path: Path, vaddr: int, size: int) -> bytes:
    """Bytes of a PPU ELF's loaded image at a guest address, from its file-backed PT_LOAD segments."""
    with open(path, "rb") as handle:
        head = handle.read(64)
        phoff = struct.unpack_from(">Q", head, 32)[0]
        phentsize, phnum = struct.unpack_from(">HH", head, 54)
        handle.seek(phoff)
        table = handle.read(phentsize * phnum)
        for i in range(phnum):
            p_type, _flags, p_offset, p_vaddr, _paddr, p_filesz = struct.unpack_from(">IIQQQQ", table, i * phentsize)
            if p_type == 1 and p_vaddr <= vaddr and vaddr + size <= p_vaddr + p_filesz:
                handle.seek(p_offset + vaddr - p_vaddr)
                return handle.read(size)
    raise GameError(f"0x{vaddr:08X}+{size} is not in the EBOOT's file-backed segments.")


class GameError(Exception):
    """A problem with the player's game files, worded for the player."""


@dataclass
class ElfInfo:
    path: Path
    sha256: str
    entry_opd: int
    known: bool


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def inspect_elf(path: Path) -> ElfInfo:
    path = Path(path)
    if not path.is_file():
        raise GameError(f"File does not exist: {path}")
    with open(path, "rb") as handle:
        head = handle.read(64)
    if head[:4] == b"SCE\x00":
        raise GameError(
            "This is an encrypted EBOOT.BIN. Decrypt it in RPCS3 (Utilities > Decrypt PS3 Binaries) "
            "and choose the resulting EBOOT.ELF."
        )
    if len(head) < 64 or head[:4] != b"\x7fELF":
        raise GameError("The file is not an ELF.")
    if head[4] != 2 or head[5] != 2:
        raise GameError("The ELF is not 64-bit big-endian (not a PS3 PPU program).")
    machine = struct.unpack_from(">H", head, 18)[0]
    if machine != 21:
        raise GameError("The ELF is not PowerPC64 (not a PS3 PPU program).")
    entry = struct.unpack_from(">Q", head, 24)[0]
    digest = sha256_file(path)
    return ElfInfo(path=path, sha256=digest, entry_opd=entry, known=digest == ELF_SHA256)


def read_param_sfo(path: Path) -> dict:
    """PARAM.SFO's text and integer entries (TITLE_ID, APP_VER, TITLE, ...)."""
    data = Path(path).read_bytes()
    if data[:4] != b"\x00PSF":
        raise GameError(f"{path} is not a PARAM.SFO.")
    key_table, data_table, count = struct.unpack_from("<III", data, 8)
    entries = {}
    for i in range(count):
        key_off, fmt, length, _max_len, data_off = struct.unpack_from("<HHIII", data, 20 + i * 16)
        end = data.index(b"\x00", key_table + key_off)
        key = data[key_table + key_off : end].decode("utf-8", "replace")
        raw = data[data_table + data_off : data_table + data_off + length]
        if fmt == 0x0404:
            entries[key] = struct.unpack("<I", raw[:4])[0]
        else:
            entries[key] = raw.rstrip(b"\x00").decode("utf-8", "replace")
    return entries


def find_game_root(chosen: Path) -> Path:
    """The folder holding PS3_GAME, from the folder the player picked (it, PS3_GAME or USRDIR)."""
    chosen = Path(chosen)
    for candidate in (chosen, chosen.parent, chosen.parent.parent):
        if (candidate / "PS3_GAME" / "PARAM.SFO").is_file():
            return candidate
    raise GameError(f"{chosen} has no PS3_GAME/PARAM.SFO. Choose the game folder (the one containing PS3_GAME).")


def check_game_root(root: Path) -> dict:
    sfo = read_param_sfo(Path(root) / "PS3_GAME" / "PARAM.SFO")
    title_id = str(sfo.get("TITLE_ID", ""))
    if title_id != TITLE_ID:
        raise GameError(f"This is game {title_id or '?'}; DivineBlade is for {TITLE_ID} ({TITLE}).")
    return sfo


def cpu_flags() -> set[str]:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("flags"):
                return set(line.split(":", 1)[1].split())
    except OSError:
        pass
    return set()


def rpcs3_hdd0_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / ".config" / "rpcs3" / "dev_hdd0",
        home / ".var" / "app" / "net.rpcs3.RPCS3" / "config" / "rpcs3" / "dev_hdd0",
        home / ".local" / "share" / "rpcs3" / "dev_hdd0",
    ]


def find_update_dirs() -> list[Path]:
    """Installed update folders (dev_hdd0/game/BCES00078) in the usual RPCS3 locations."""
    found = []
    for hdd0 in rpcs3_hdd0_candidates():
        candidate = hdd0 / "game" / TITLE_ID
        if (candidate / "USRDIR").is_dir():
            found.append(candidate)
    return found


def check_update_dir(path: Path) -> dict:
    """The update folder (…/game/BCES00078): its PARAM.SFO if it has one."""
    path = Path(path)
    if path.name == "USRDIR":
        path = path.parent
    if not (path / "USRDIR").is_dir():
        raise GameError(f"{path} has no USRDIR. Choose the {TITLE_ID} folder in RPCS3 dev_hdd0/game.")
    sfo_path = path / "PARAM.SFO"
    return read_param_sfo(sfo_path) if sfo_path.is_file() else {}


def find_decrypted_eboot(update_dir: Path) -> Path | None:
    """RPCS3 writes the decrypted EBOOT next to the encrypted one, as EBOOT.elf."""
    usrdir = Path(update_dir) / "USRDIR"
    for name in ("EBOOT.elf", "EBOOT.ELF"):
        if (usrdir / name).is_file():
            return usrdir / name
    return None
