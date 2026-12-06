"""Unit tests for the launcher: no game files, no network, no GPU."""
import importlib.util
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "launcher"))

from divineblade import checks, game, jobs, pipeline, run, settings, timebase, updater  # noqa: E402


def make_sfo(entries: dict) -> bytes:
    keys, data, index = b"", b"", b""
    for key, value in entries.items():
        if isinstance(value, int):
            raw, fmt = struct.pack("<I", value), 0x0404
        else:
            raw, fmt = value.encode() + b"\x00", 0x0204
        index += struct.pack("<HHIII", len(keys), fmt, len(raw), len(raw), len(data))
        keys += key.encode() + b"\x00"
        data += raw
    key_table = 20 + len(index)
    data_table = key_table + len(keys)
    header = b"\x00PSF" + struct.pack("<IIII", 0x101, key_table, data_table, len(entries))
    return header + index + keys + data


def make_elf(machine=21, big_endian=True, entry=0xEAFB38) -> bytes:
    head = bytearray(64)
    head[:4] = b"\x7fELF"
    head[4] = 2
    head[5] = 2 if big_endian else 1
    struct.pack_into(">H", head, 18, machine)
    struct.pack_into(">Q", head, 24, entry)
    return bytes(head) + b"\x00" * 64


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"DIVINEBLADE_DATA": str(self.dir / "data")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class GameTests(Temp):
    def test_param_sfo(self):
        path = self.dir / "PARAM.SFO"
        path.write_bytes(make_sfo({"TITLE_ID": "BCES00078", "APP_VER": "01.10", "TITLE": "Heavenly Sword", "RESOLUTION": 63}))
        sfo = game.read_param_sfo(path)
        self.assertEqual(sfo["TITLE_ID"], "BCES00078")
        self.assertEqual(sfo["APP_VER"], "01.10")
        self.assertEqual(sfo["RESOLUTION"], 63)

    def test_game_root_from_any_level(self):
        usrdir = self.dir / "HS" / "PS3_GAME" / "USRDIR"
        usrdir.mkdir(parents=True)
        (usrdir.parent / "PARAM.SFO").write_bytes(make_sfo({"TITLE_ID": "BCES00078"}))
        for chosen in (self.dir / "HS", usrdir.parent, usrdir):
            self.assertEqual(game.find_game_root(chosen), self.dir / "HS")
        game.check_game_root(self.dir / "HS")

    def test_wrong_game(self):
        (self.dir / "X" / "PS3_GAME").mkdir(parents=True)
        (self.dir / "X" / "PS3_GAME" / "PARAM.SFO").write_bytes(make_sfo({"TITLE_ID": "BLUS30443"}))
        with self.assertRaises(game.GameError):
            game.check_game_root(self.dir / "X")

    def test_elf_checks(self):
        good = self.dir / "EBOOT.ELF"
        good.write_bytes(make_elf())
        info = game.inspect_elf(good)
        self.assertEqual(info.entry_opd, 0xEAFB38)
        self.assertFalse(info.known)  # synthetic bytes are not the real game
        for name, data in (("enc.bin", b"SCE\x00" + b"\x00" * 100), ("le.elf", make_elf(big_endian=False)),
                           ("spu.elf", make_elf(machine=23)), ("txt", b"hello")):
            (self.dir / name).write_bytes(data)
            with self.assertRaises(game.GameError, msg=name):
                game.inspect_elf(self.dir / name)


class UpdateDirTests(Temp):
    def test_update_and_hdd0(self):
        update = self.dir / "rpcs3" / "dev_hdd0" / "game" / "BCES00078"
        (update / "USRDIR").mkdir(parents=True)
        (update / "PARAM.SFO").write_bytes(make_sfo({"TITLE_ID": "BCES00078", "APP_VER": "01.10"}))
        self.assertEqual(game.check_update_dir(update / "USRDIR")["APP_VER"], "01.10")
        self.assertIsNone(game.find_decrypted_eboot(update))
        (update / "USRDIR" / "EBOOT.elf").write_bytes(make_elf())
        self.assertEqual(game.find_decrypted_eboot(update).name, "EBOOT.elf")
        with mock.patch.object(Path, "home", return_value=self.dir / "home"):
            (self.dir / "home" / ".config").mkdir(parents=True)
            (self.dir / "home" / ".config" / "rpcs3").symlink_to(self.dir / "rpcs3")
            self.assertEqual(game.find_update_dirs(), [self.dir / "home" / ".config" / "rpcs3" / "dev_hdd0" / "game" / "BCES00078"])
        hdd0 = run.prepare_hdd0(settings.Settings(update_dir=str(update)))
        self.assertTrue((hdd0 / "game" / "BCES00078" / "USRDIR" / "EBOOT.elf").exists())
        self.assertTrue((hdd0 / "home" / "00000001" / "savedata").is_dir())
        other = self.dir / "other"
        (other / "USRDIR").mkdir(parents=True)
        run.prepare_hdd0(settings.Settings(update_dir=str(other)))
        self.assertEqual(Path(os.readlink(hdd0 / "game" / "BCES00078")), other)
        env = run.game_env(settings.Settings(game_root="/g", update_dir=str(other), extra_env="RSX_W=999"))
        self.assertEqual(env["PS3_VFS_ROOT"], "/g")
        self.assertEqual(env["PS3_HDD0_ROOT"], str(hdd0))
        self.assertEqual(env["RSX_W"], "999")
        self.assertEqual(env["DIVINEBLADE_STATS"], "1")


class StampTests(Temp):
    def test_roundtrip(self):
        st = jobs.Stamp(self.dir / "s" / "x.json")
        self.assertFalse(st.matches({"a": 1}))
        st.write({"a": 1}, files=3)
        self.assertTrue(st.matches({"a": 1}))
        self.assertFalse(st.matches({"a": 2}))
        st.clear()
        self.assertIsNone(st.read())

    def test_fingerprint_stable(self):
        self.assertEqual(jobs.fingerprint({"b": 1, "a": 2}), jobs.fingerprint({"a": 2, "b": 1}))

    def test_job_runs_and_fails(self):
        lines = []
        job = jobs.Job(log=lines.append)
        self.assertEqual(job.run([sys.executable, "-c", "print('hi')"]), 0)
        self.assertIn("hi", lines)
        with self.assertRaises(jobs.StepFailed):
            job.run([sys.executable, "-c", "raise SystemExit(3)"])
        self.assertEqual(job.run([sys.executable, "-c", "raise SystemExit(3)"], check=False), 3)

    def test_job_timeout(self):
        job = jobs.Job(log=lambda line: None)
        rc = job.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1, check=False)
        self.assertNotEqual(rc, 0)


class PipelineTests(Temp):
    def test_pin(self):
        pin = pipeline.read_pin(ROOT)
        self.assertRegex(pin["commit"], r"^[0-9a-f]{40}$")
        self.assertTrue(pin["repo"].startswith("https://github.com/"))

    def test_jobs_positive(self):
        self.assertGreaterEqual(pipeline.default_jobs(), 1)

    def test_status_without_anything(self):
        st = pipeline.status(settings.Settings())
        self.assertEqual(st, {"lift-ppu": "missing", "lift-spu": "missing", "build": "missing"})


class TraceSamplingTests(unittest.TestCase):
    def test_routine_lines_sampled_errors_preserved(self):
        sampler = run.RoutineTraceSampler()
        line = "[evt] port_send(port=4 data=0x5/0x0/0x0)"
        self.assertEqual(sum(sampler.keep(line) for _ in range(256)), 65)
        self.assertEqual(sampler.omitted, 191)
        self.assertTrue(sampler.keep(line + "[spu_interp] unimplemented op"))
        self.assertTrue(sampler.keep("[evt] port_send(port=4): queue 4 FULL -> EBUSY"))
        full = run.RoutineTraceSampler(full=True)
        self.assertTrue(all(full.keep(line) for _ in range(300)))


class TimebaseTests(Temp):
    def test_exact_operands_and_other_sprs(self):
        old = (b"    /* mfspr r3, 268: unsupported SPR -- no-op */;\n"
               b"    /* mfspr r7, TBU: unsupported SPR -- no-op */;\n"
               b"    /* mfspr r31, 0x10c: unsupported SPR -- no-op */;\n"
               b"    /* mfspr r0, 269: unsupported SPR -- no-op */;\n"
               b"    /* mfspr r4, 272: unsupported SPR -- no-op */;\n"
               b"    /* mtspr 268, r3: unsupported SPR -- no-op */;\n")
        new, count = timebase.patch_source(old)
        self.assertEqual(count, {"TBL": 2, "TBU": 2})
        self.assertIn(b"ctx->gpr[3] = ppu_timebase_now();", new)
        self.assertIn(b"ctx->gpr[7] = (ppu_timebase_now() >> 32);", new)
        self.assertIn(b"ctx->gpr[31] = ppu_timebase_now();", new)
        self.assertIn(b"mfspr r4, 272: unsupported SPR", new)
        self.assertIn(b"mtspr 268, r3: unsupported SPR", new)
        self.assertEqual(timebase.patch_source(new), (new, {"TBL": 0, "TBU": 0}))

    def test_only_changed_files_written(self):
        folder = self.dir / "recomp"
        folder.mkdir()
        a, b = folder / "a.cpp", folder / "b.cpp"
        a.write_bytes(b"/* mfspr r1, 0X10D: unsupported SPR -- no-op */;")
        b.write_bytes(b"void untouched() {}")
        before = b.stat().st_mtime_ns
        info = timebase.patch_lift(folder)
        self.assertEqual(info["changed_files"], 1)
        self.assertEqual(info["TBU"], 1)
        self.assertEqual(b.stat().st_mtime_ns, before)
        a_time = a.stat().st_mtime_ns
        info = timebase.patch_lift(folder)
        self.assertEqual(info["changed_files"], 0)
        self.assertEqual(info["TBU"], 1)
        self.assertEqual(a.stat().st_mtime_ns, a_time)

    def test_legacy_stamp_migrates_without_lifter(self):
        out = pipeline.paths.work_dir() / "recomp"
        out.mkdir(parents=True)
        (out / "ppu_recomp.h").write_text("")
        (out / "a.cpp").write_text("/* mfspr r3, TBL: unsupported SPR -- no-op */;")
        elf = game.ElfInfo(path=self.dir / "EBOOT.ELF", sha256=game.ELF_SHA256,
                           entry_opd=0xEAFB38, known=True)
        cfg = settings.Settings(eboot_elf=str(elf.path))
        wanted = pipeline.lift_inputs(cfg, elf)
        self.assertEqual(wanted["timebase"], timebase.PROFILE)
        pipeline.stamp("lift-ppu").write({k: v for k, v in wanted.items() if k != "timebase"})
        job = jobs.Job(log=lambda line: None)
        with mock.patch.object(pipeline, "ensure_ps3recomp", return_value=self.dir), \
             mock.patch.object(pipeline, "checked_elf", return_value=elf), \
             mock.patch.object(job, "run") as invoke:
            self.assertEqual(pipeline.lift_ppu(job, cfg), out)
            invoke.assert_not_called()
        self.assertTrue(pipeline.stamp("lift-ppu").matches(wanted))
        self.assertIn("ppu_timebase_now()", (out / "a.cpp").read_text())


class SettingsTests(Temp):
    def test_roundtrip_and_unknown_keys(self):
        s = settings.Settings(renderer="legacy", resolution="1920x1080", extra_env="A=1\n# c\nB = two\nbad")
        s.save()
        raw = json.loads((self.dir / "data" / "settings.json").read_text())
        raw["from_the_future"] = True
        (self.dir / "data" / "settings.json").write_text(json.dumps(raw))
        loaded = settings.Settings.load()
        self.assertEqual(loaded.renderer, "legacy")
        self.assertEqual(loaded.size(), (1920, 1080))
        self.assertEqual(loaded.extra_env_dict(), {"A": "1", "B": "two"})



class StableAppdirTests(Temp):
    def test_payload_paths_go_through_the_link(self):
        from divineblade import paths

        for name in ("mount_a", "mount_b"):
            (self.dir / name / "app" / "port").mkdir(parents=True)
            (self.dir / name / "app" / "VERSION").write_text("9.9.9")
        link = self.dir / "data" / "appimage"
        source = self.dir / "data" / "source"
        with mock.patch.dict(os.environ, {"APPDIR": str(self.dir / "mount_a")}):
            self.assertEqual(paths.port_dir(), source / "port")
            self.assertEqual(os.readlink(source), str(link / "app"))
            self.assertEqual(os.readlink(link), str(self.dir / "mount_a"))
            self.assertEqual(paths.stable(self.dir / "mount_a" / "python" / "bin" / "python3"),
                             str(link / "python" / "bin" / "python3"))
            self.assertEqual(paths.stable("/usr/bin/cc"), "/usr/bin/cc")
        with mock.patch.dict(os.environ, {"APPDIR": str(self.dir / "mount_b")}):
            self.assertEqual(paths.port_dir(), source / "port")
            self.assertEqual(os.readlink(link), str(self.dir / "mount_b"))

    def test_cmake_home(self):
        bdir = self.dir / "b"
        bdir.mkdir()
        self.assertIsNone(pipeline.cmake_home(bdir))
        (bdir / "CMakeCache.txt").write_text("FOO:BOOL=ON\nCMAKE_HOME_DIRECTORY:INTERNAL=/tmp/.mount_x/app/port\n")
        self.assertEqual(pipeline.cmake_home(bdir), "/tmp/.mount_x/app/port")


class AppUpdateTests(Temp):
    """Small updates: app files unpacked into the data folder, for the running AppImage's base only."""

    def setUp(self):
        super().setUp()
        self.mount = self.dir / "mount"
        self.make_app(self.mount / "app", "1.0.0", "base-a")
        patcher = mock.patch.dict(os.environ, {"APPDIR": str(self.mount)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("DIVINEBLADE_APP_ROOT", None)

    @staticmethod
    def make_app(root: Path, version: str, base: str) -> None:
        (root / "launcher" / "divineblade").mkdir(parents=True, exist_ok=True)
        (root / "launcher" / "divineblade" / "__main__.py").write_text("")
        (root / "port").mkdir(exist_ok=True)
        (root / "port" / "hs_port.cpp").write_text(version)
        (root / "VERSION").write_text(version + "\n")
        (root / "BASE_ID").write_text(base + "\n")

    def archive(self, version: str, base: str = "base-a") -> Path:
        import tarfile

        src = self.dir / f"src-{version}-{base}"
        self.make_app(src, version, base)
        out = self.dir / f"app-{version}-{base}.tar.gz"
        with tarfile.open(out, "w:gz") as tar:
            for path in sorted(src.rglob("*")):
                tar.add(path, arcname=path.relative_to(src).as_posix(), recursive=False)
        return out

    def test_install_rollback_and_refusals(self):
        from divineblade import paths

        self.assertEqual(updater.base_id(), "base-a")
        self.assertFalse(updater.app_update_applies())
        target = updater.install_app_archive(self.archive("1.1.0"))
        self.assertEqual((target / "VERSION").read_text().strip(), "1.1.0")
        self.assertTrue(updater.app_update_applies())
        updater.install_app_archive(self.archive("1.2.0"))
        self.assertEqual((paths.app_update_dir() / "VERSION").read_text().strip(), "1.2.0")
        self.assertEqual((self.dir / "data" / "app.previous" / "VERSION").read_text().strip(), "1.1.0")
        with self.assertRaises(updater.UpdateError):
            updater.install_app_archive(self.archive("1.3.0", base="base-b"))
        with self.assertRaises(updater.UpdateError):
            updater.install_app_archive(self.archive("0.9.0"))
        self.assertEqual((paths.app_update_dir() / "VERSION").read_text().strip(), "1.2.0")
        updater.rollback()
        self.assertEqual((paths.app_update_dir() / "VERSION").read_text().strip(), "1.1.0")

    def test_source_link_follows_the_chosen_app_files(self):
        from divineblade import paths

        updater.install_app_archive(self.archive("1.1.0"))
        source = self.dir / "data" / "source"
        self.assertEqual(paths.port_dir(), source / "port")
        self.assertEqual(os.readlink(source), str(self.dir / "data" / "appimage" / "app"))
        with mock.patch.dict(os.environ, {"DIVINEBLADE_APP_ROOT": str(paths.app_update_dir())}):
            self.assertTrue(paths.running_app_update())
            self.assertEqual(paths.port_dir(), source / "port")
            self.assertEqual(os.readlink(source), str(paths.app_update_dir()))
            self.assertTrue(updater.disable_app_update("test"))
            self.assertTrue((paths.app_update_dir() / "DISABLED").exists())

    def test_base_id_is_stable_and_follows_packaging(self):
        spec = importlib.util.spec_from_file_location("base_id", ROOT / "packaging" / "base_id.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.base_id(ROOT), module.base_id(ROOT))
        self.assertRegex(module.base_id(ROOT), r"^[0-9a-f]{20}$")


class RawSpuTests(Temp):
    def test_read_vaddr_and_fingerprint(self):
        code = bytes(range(256)) * 4
        phdrs = [(1, 5, 0x1000, 0x10000, 0x200), (1, 6, 0x1200, 0x10000000, 0x1000)]
        head = bytearray(64)
        head[:6] = b"\x7fELF\x02\x02"
        struct.pack_into(">Q", head, 32, 64)
        struct.pack_into(">HH", head, 54, 56, len(phdrs))
        table = b"".join(struct.pack(">IIQQQQQQ", t, f, o, v, v, n, n, 16) for t, f, o, v, n in phdrs)
        image = bytearray(0x2200)
        image[:64] = head
        image[64:64 + len(table)] = table
        image[0x1680:0x1680 + len(code)] = code
        path = self.dir / "e.elf"
        path.write_bytes(image)
        self.assertEqual(game.read_vaddr(path, 0x10000480, len(code)), code)
        with self.assertRaises(game.GameError):
            game.read_vaddr(path, 0x10000F00, 0x400)
        # ps3recomp's FNV-1a-64 (its own offset basis), as runtime/spu/spu_workload.c computes it.
        self.assertEqual(game.fnv1a64(b""), 1469598103934665603)
        self.assertEqual(game.fnv1a64(b"a"), ((1469598103934665603 ^ 0x61) * 1099511628211) & (2**64 - 1))

    def test_missing_policy_module_is_reported(self):
        report = run.RunReport(log_path=self.dir / "x.log")
        run.LogWatcher(report)("[cellSpurs] wid=0 PM NOT LIFTED (fp=0x6B514E2ED3D9A6C6 size=11136) -- workload will not run")
        self.assertEqual(report.spu_misses, {"0x6B514E2ED3D9A6C6": 11136})

class LogWatcherTests(unittest.TestCase):
    def test_milestones_and_fps(self):
        report = run.RunReport(log_path=Path("x"))
        events = []
        watcher = run.LogWatcher(report, lambda kind, value: events.append((kind, value)))
        lines = [
            "[divineblade] version 0.1.0, renderer route vulkan",
            "[boot] VFS root: /games/hs",
            "[rsx_out] route vulkan (the new path on its Vulkan backend)",
            "[boot] MAIN guest thread tid=12",
            "[cellGame] BootCheck()",
            "[hle] unimplemented NID 0x1234 in cellFoo",
            "[hle] unimplemented NID 0x1234 in cellFoo",
        ]
        lines += [f"[divineblade-stats] t={i}.0 flips={i * 30} presented={i * 30} fps={30 if i else 0}.0 present_fps=30.0"
                  for i in range(0, 13)]
        for line in lines:
            watcher(line)
        self.assertEqual(report.route, "vulkan")
        for key in ("runner", "elf", "renderer", "guest", "bootcheck", "first_frame", "steady"):
            self.assertIn(key, report.reached, key)
        self.assertEqual(report.furthest(), "Flips presented for 10 s (visibility unverified)")
        self.assertEqual(report.problems["[hle] unimplemented NID 0x1234 in cellFoo"], 2)
        summary = report.fps_summary()
        self.assertAlmostEqual(summary["avg"], 30.0)
        self.assertEqual(summary["seconds"], 12)
        self.assertIn(("milestone", "First flip presented (visibility unverified)"), events)

    def test_stalled_after_intro(self):
        report = run.RunReport(log_path=Path("x"))
        report.reached["steady"] = 10.0
        report.fps = [(float(i), 60.0 if i <= 40 else 0.0) for i in range(1, 181)]
        self.assertEqual(report.flip_activity()["trailing_idle_s"], 140.0)
        self.assertEqual(report.flip_activity()["active_samples"], 40)
        verdict = checks.boot_verdict(report)
        self.assertFalse(verdict.ok)
        self.assertIn("40.0 s", verdict.detail)

    def test_black_buffer_not_success(self):
        report = run.RunReport(log_path=Path("x"))
        watcher = run.LogWatcher(report)
        for i in range(1, 12):
            watcher(f"[divineblade-stats] t={i}.0 flips={i*60} presented={i*60} fps=60.0 present_fps=60.0")
        self.assertIn("steady", report.reached)
        self.assertIsNone(checks.boot_verdict(report).ok)
        for i in range(2):
            watcher(f"[probe] display buffer {i} ea=0xC0010000 size=3686400 nonzero=0.0% mean bytes 0.0 0.0 0.0 0.0")
        self.assertFalse(checks.boot_verdict(report).ok)
        watcher("[probe] display buffer 1 ea=0xC0394000 size=3686400 nonzero=42.0%")
        self.assertIsNone(checks.boot_verdict(report).ok)

    def test_flips_without_present_not_steady(self):
        report = run.RunReport(log_path=Path("x"))
        watcher = run.LogWatcher(report)
        for i in range(1, 12):
            watcher(f"[divineblade-stats] t={i}.0 flips={i*60} presented=0 fps=60.0 present_fps=0.0")
        self.assertNotIn("first_frame", report.reached)
        self.assertNotIn("steady", report.reached)


class UpdaterTests(Temp):
    def test_version_order(self):
        v = updater.parse_version
        self.assertLess(v("0.1.0"), v("0.1.1"))
        self.assertLess(v("0.2.0-rc1"), v("0.2.0"))
        self.assertLess(v("0.9.9"), v("v0.10.0"))

    def _releases(self, *specs):
        data = []
        for tag, pre in specs:
            data.append({"tag_name": tag, "draft": False, "prerelease": pre, "body": f"notes {tag}", "assets": [
                {"name": updater.ASSET, "browser_download_url": f"https://x/{tag}/a", "size": 10},
                {"name": updater.ASSET + ".sha256", "browser_download_url": f"https://x/{tag}/s", "size": 1},
            ]})
        return data

    def test_check_channels(self):
        data = self._releases(("v0.1.0", False), ("v0.2.0", False), ("v0.3.0-rc1", True))
        response = mock.MagicMock()
        response.__enter__.return_value = response
        with mock.patch.object(updater, "_get", return_value=response), \
             mock.patch("json.load", return_value=data), mock.patch.object(updater, "__version__", "0.1.0"):
            self.assertEqual(updater.check("stable").version, "0.2.0")
            self.assertEqual(updater.check("prerelease").version, "0.3.0-rc1")
        with mock.patch.object(updater, "_get", return_value=response), \
             mock.patch("json.load", return_value=data), mock.patch.object(updater, "__version__", "0.2.0"):
            self.assertIsNone(updater.check("stable"))

    def test_install_verifies_and_rolls_back(self):
        import hashlib
        payload = b"new appimage bytes"
        target = self.dir / "DivineBlade-x86_64.AppImage"
        target.write_bytes(b"old")
        rel = updater.Release("0.2.0", "v0.2.0", "", False, "https://x/a", "https://x/s", len(payload))

        def fake_get(url, timeout=20):
            body = hashlib.sha256(payload).hexdigest().encode() + b"  x" if url.endswith("/s") else payload
            response = mock.MagicMock()
            response.__enter__.return_value = response
            chunks = [body, b""]
            response.read.side_effect = lambda n=-1: chunks.pop(0) if n != -1 else body
            response.headers = {"Content-Length": str(len(body))}
            return response

        with mock.patch.dict(os.environ, {"APPIMAGE": str(target)}), mock.patch.object(updater, "_get", fake_get):
            updater.install(rel)
            self.assertEqual(target.read_bytes(), payload)
            self.assertTrue(os.access(target, os.X_OK))
            updater.rollback()
            self.assertEqual(target.read_bytes(), b"old")

    def test_install_rejects_bad_checksum(self):
        target = self.dir / "DivineBlade-x86_64.AppImage"
        target.write_bytes(b"old")
        rel = updater.Release("0.2.0", "v0.2.0", "", False, "https://x/a", "https://x/s", 3)

        def fake_get(url, timeout=20):
            body = b"0" * 64 if url.endswith("/s") else b"bad"
            response = mock.MagicMock()
            response.__enter__.return_value = response
            chunks = [body, b""]
            response.read.side_effect = lambda n=-1: chunks.pop(0) if n != -1 else body
            response.headers = {}
            return response

        with mock.patch.dict(os.environ, {"APPIMAGE": str(target)}), mock.patch.object(updater, "_get", fake_get):
            with self.assertRaises(updater.UpdateError):
                updater.install(rel)
        self.assertEqual(target.read_bytes(), b"old")


class ExportRuntimeTests(unittest.TestCase):
    def test_reads_cmake_lists(self):
        spec = importlib.util.spec_from_file_location("export_runtime", ROOT / "packaging" / "export_runtime.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "deps.cmake"
            f.write_text('set(PS3RECOMP_RUNTIME_DEPS\n    "/a/libSDL3.a"\n    "/b/libglslang.a")\n'
                         'set(OTHER "x")\nset(DEFS "A;B=1")\n')
            self.assertEqual(mod.read_cmake_list(f, "PS3RECOMP_RUNTIME_DEPS"), ["/a/libSDL3.a", "/b/libglslang.a"])
            self.assertEqual(mod.read_cmake_list(f, "DEFS"), ["A", "B=1"])


if __name__ == "__main__":
    unittest.main()


def test_logwatcher_spu_miss(tmp_path):
    from divineblade import run as run_mod
    report = run_mod.RunReport(log_path=tmp_path / "x.log")
    watcher = run_mod.LogWatcher(report)
    for _ in range(3):
        watcher("[spurs-job] dispatch MISS fp=0x00000000DEADBEEF size=4096 job=0x00001000 (#1)")
    assert report.spu_misses == {"0x00000000DEADBEEF": 4096}
    assert report.to_dict()["spu_misses"]
