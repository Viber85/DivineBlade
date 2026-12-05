"""Command line: every launcher action without the window (and what CI drives)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, checks, game, paths, pipeline, run, updater
from .jobs import Cancelled, Job, StepFailed
from .settings import RENDERERS, Settings


def _job() -> Job:
    job = Job(log_file=paths.data_dir() / "launcher.log")
    job.progress = lambda fraction, text: print(f"[{fraction * 100:5.1f}%] {text}", flush=True)
    return job


def cmd_status(settings: Settings, args) -> int:
    print(f"DivineBlade {__version__}")
    print(f"Podaci:      {paths.data_dir()}")
    print(f"ps3recomp:   {pipeline.read_pin()['commit'][:12]} ({paths.ps3recomp_dir()})")
    print(f"Runtime:     {paths.runtime_build_dir() or 'gradi se iz izvora'}")
    print(f"Igra:        {settings.game_root or '-'}")
    print(f"Update:      {settings.update_dir or '-'}")
    print(f"EBOOT.ELF:   {settings.eboot_elf or '-'}")
    for step, state in pipeline.status(settings).items():
        print(f"  {step:9s} {state}")
    return 0


def cmd_setup(settings: Settings, args) -> int:
    if args.game:
        root = game.find_game_root(Path(args.game).expanduser())
        sfo = game.check_game_root(root)
        settings.game_root = str(root)
        print(f"Igra: {sfo.get('TITLE', '?')} {sfo.get('TITLE_ID')} {sfo.get('APP_VER', '')} u {root}")
    if args.update:
        update = Path(args.update).expanduser()
        sfo = game.check_update_dir(update)
        settings.update_dir = str(update.parent if update.name == "USRDIR" else update)
        print(f"Update: {sfo.get('APP_VER', '?')} u {settings.update_dir}")
        found = game.find_decrypted_eboot(Path(settings.update_dir))
        if found and not args.eboot:
            args.eboot = str(found)
    elif not settings.update_dir:
        for candidate in game.find_update_dirs():
            settings.update_dir = str(candidate)
            print(f"Update pronađen: {candidate}")
            break
    if args.eboot:
        info = game.inspect_elf(Path(args.eboot).expanduser())
        settings.eboot_elf = str(info.path.resolve())
        print(f"EBOOT.ELF: {info.sha256} ({'poznata verzija' if info.known else 'NEPOZNATA verzija'})")
    for key in ("renderer", "resolution"):
        if getattr(args, key):
            setattr(settings, key, getattr(args, key))
    if args.jobs is not None:
        settings.build_jobs = args.jobs
    settings.save()
    return 0


def cmd_step(settings: Settings, args) -> int:
    job = _job()
    steps = {
        "lift-ppu": pipeline.lift_ppu,
        "lift-spu": pipeline.lift_spu,
        "build": pipeline.build,
        "all": pipeline.build_all,
    }
    steps[args.step](job, settings, force=args.force)
    return 0


def cmd_run(settings: Settings, args) -> int:
    job = _job()
    report = run.run_game(job, settings, seconds=args.seconds, renderer=args.renderer)
    print(f"Najdalje: {report.furthest()}; fps: {report.fps_summary()}")
    return 0 if report.exit_code in (0, None, -15) else 1


def cmd_test(settings: Settings, args) -> int:
    job = _job()
    if args.seconds:
        settings.test_seconds = args.seconds
    failed = False
    for name in args.names:
        print(f"=== {checks.TESTS.get(name, name)} ===")
        for check in checks.run_test(job, settings, name):
            mark = {True: "OK  ", False: "FAIL", None: "WARN"}[check.ok]
            print(f"[{mark}] {check.name}: {check.detail}")
            failed |= check.ok is False
    return 1 if failed else 0


def cmd_update(settings: Settings, args) -> int:
    if args.rollback:
        print(f"Vraćeno: {updater.rollback()}")
        return 0
    release = updater.check(args.channel or settings.update_channel)
    if not release:
        print(f"Nema novije verzije (trenutna {__version__}).")
        return 0
    print(f"Nova verzija: {release.version}\n{release.notes}")
    if args.check:
        return 0
    updater.install(release, lambda f, text: print(f"[{f * 100:5.1f}%] {text}", flush=True))
    print("Ažurirano. Pokreni DivineBlade ponovno.")
    return 0


def cmd_export(settings: Settings, args) -> int:
    print(checks.export_diagnostics(_job(), settings))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="divineblade", description="DivineBlade: Heavenly Sword PC port")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("gui", help="grafički launcher (zadano)")
    sub.add_parser("status", help="stanje igre, lifta i builda")
    p = sub.add_parser("setup", help="odaberi datoteke igre i postavke")
    p.add_argument("--game", help="mapa igre (s PS3_GAME)")
    p.add_argument("--eboot", help="dekriptirani EBOOT.ELF")
    p.add_argument("--update", help="instalirani update 1.10 (RPCS3 dev_hdd0/game/BCES00078)")
    p.add_argument("--renderer", choices=list(RENDERERS))
    p.add_argument("--resolution")
    p.add_argument("--jobs", type=int)
    for step in ("lift-ppu", "lift-spu", "build", "all"):
        p = sub.add_parser(step, help={"all": "lift + build, preskače nepromijenjeno"}.get(step, step))
        p.add_argument("--force", action="store_true", help="ponovi i ako se ništa nije promijenilo")
        p.set_defaults(step=step)
    p = sub.add_parser("run", help="pokreni igru")
    p.add_argument("--renderer", choices=list(RENDERERS))
    p.add_argument("--seconds", type=float, help="zaustavi nakon toliko sekundi")
    p = sub.add_parser("test", help="pokreni testove")
    p.add_argument("names", nargs="+", choices=list(checks.TESTS))
    p.add_argument("--seconds", type=int)
    p = sub.add_parser("update", help="provjeri i instaliraj novu verziju AppImagea")
    p.add_argument("--check", action="store_true", help="samo provjeri")
    p.add_argument("--channel", choices=["stable", "prerelease"])
    p.add_argument("--rollback", action="store_true", help="vrati prethodnu verziju")
    sub.add_parser("export", help="spremi dijagnostiku u zip")
    args = parser.parse_args(argv)

    if args.command in (None, "gui"):
        from .gui import main as gui_main

        return gui_main()
    settings = Settings.load()
    handlers = {
        "status": cmd_status, "setup": cmd_setup, "run": cmd_run, "test": cmd_test,
        "update": cmd_update, "export": cmd_export,
    }
    try:
        handler = handlers.get(args.command, cmd_step)
        return handler(settings, args)
    except (StepFailed, game.GameError, updater.UpdateError) as exc:
        print(f"GREŠKA: {exc}", file=sys.stderr)
        return 1
    except Cancelled:
        print("Prekinuto.", file=sys.stderr)
        return 130
    except KeyboardInterrupt:
        return 130
