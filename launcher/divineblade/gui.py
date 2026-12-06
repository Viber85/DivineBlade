"""The launcher window (Tkinter: part of the bundled Python, nothing else to ship)."""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import traceback
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import __version__, checks, game, paths, pipeline, run, updater
from .jobs import Cancelled, Job, StepFailed
from .settings import CHANNELS, RENDERERS, RESOLUTIONS, Settings

BG, PANEL, FG, MUTED, ACCENT = "#15181e", "#1e232b", "#e6e1d8", "#9aa3ad", "#d9b47c"
OK_FG, WARN_FG, BAD_FG = "#7fc97f", "#e6c35c", "#e07a6f"
STATE_TEXT = {"ok": ("done", OK_FG), "stale": ("needs a re-run", WARN_FG), "missing": ("not done", MUTED)}


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.settings = Settings.load()
        self.events: queue.Queue = queue.Queue()
        self.job: Job | None = None
        self.pending_release: updater.Release | None = None
        root.title(f"DivineBlade {__version__}")
        root.geometry("1100x760")
        root.minsize(860, 600)
        self._style()

        header = ttk.Frame(root, style="Head.TFrame", padding=(16, 10))
        header.pack(fill="x")
        ttk.Label(header, text="DIVINEBLADE", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text=f"  Heavenly Sword · PC port · {__version__}", style="Muted.TLabel").pack(side="left")
        self.update_banner = ttk.Label(header, text="", style="Accent.TLabel", cursor="hand2")
        self.update_banner.pack(side="right")
        self.update_banner.bind("<Button-1>", lambda e: self.notebook.select(self.pages["update"]))

        self.notebook = ttk.Notebook(root)
        self.pages = {}
        for key, title in (("home", "Home"), ("game", "Game"), ("build", "Build"), ("play", "Run"),
                           ("tests", "Tests"), ("update", "Update")):
            frame = ttk.Frame(self.notebook, padding=16)
            self.notebook.add(frame, text=title)
            self.pages[key] = frame
        self._home()
        self._game()
        self._build()
        self._play()
        self._tests()
        self._update()

        footer = ttk.Frame(root, padding=(10, 6))
        footer.pack(side="bottom", fill="x")
        self.progress = ttk.Progressbar(footer, mode="determinate", maximum=1.0)
        self.progress.pack(fill="x")
        row = ttk.Frame(footer)
        row.pack(fill="x", pady=(4, 0))
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(row, textvariable=self.status_var).pack(side="left")
        self.cancel_button = ttk.Button(row, text="Cancel", command=self.cancel, state="disabled")
        self.cancel_button.pack(side="right")
        self.log_toggle = ttk.Button(row, text="Show log", command=self.toggle_log)
        self.log_toggle.pack(side="right", padx=6)
        self.log_frame = ttk.Frame(root, padding=(10, 0, 10, 10))
        self.log_text = tk.Text(self.log_frame, height=12, bg="#0e1014", fg=FG, insertbackground=FG,
                                font=("monospace", 9), relief="flat", wrap="none")
        scroll = ttk.Scrollbar(self.log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(6, 0))

        self.refresh()
        root.after(100, self.pump)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        if self.settings.check_updates_on_start and updater.can_self_update():
            self.start("update-check", self._check_update_quiet, quiet=True)

    # --- look ----------------------------------------------------------------
    def _style(self) -> None:
        self.root.configure(bg=BG)
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, bordercolor=PANEL,
                        font=("sans-serif", 10))
        style.configure("TFrame", background=BG)
        style.configure("Head.TFrame", background=PANEL)
        style.configure("Card.TFrame", background=PANEL)
        style.configure("TLabel", background=BG, foreground=FG)
        style.configure("Card.TLabel", background=PANEL, foreground=FG)
        style.configure("Title.TLabel", background=PANEL, foreground=ACCENT, font=("sans-serif", 18, "bold"))
        style.configure("Muted.TLabel", background=PANEL, foreground=MUTED)
        style.configure("Accent.TLabel", background=PANEL, foreground=ACCENT, font=("sans-serif", 10, "bold"))
        style.configure("H.TLabel", font=("sans-serif", 13, "bold"), foreground=ACCENT)
        style.configure("Hint.TLabel", foreground=MUTED)
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(16, 8))
        style.map("TNotebook.Tab", background=[("selected", BG)], foreground=[("selected", ACCENT)])
        style.configure("TButton", background=PANEL, foreground=FG, padding=(12, 6))
        style.map("TButton", background=[("active", "#2a313b"), ("disabled", BG)], foreground=[("disabled", MUTED)])
        style.configure("Big.TButton", font=("sans-serif", 12, "bold"), padding=(20, 12), foreground=ACCENT)
        style.configure("TCheckbutton", background=BG, foreground=FG)
        style.configure("Card.TCheckbutton", background=PANEL, foreground=FG)
        style.map("Card.TCheckbutton", background=[("active", PANEL)])
        style.configure("TCombobox", fieldbackground=PANEL, foreground=FG, background=PANEL, arrowcolor=FG)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)],
                  selectbackground=[("readonly", PANEL)], selectforeground=[("readonly", FG)])
        style.configure("TSpinbox", fieldbackground=PANEL, foreground=FG, arrowcolor=FG)
        style.configure("TEntry", fieldbackground=PANEL, foreground=FG, insertcolor=FG)
        self.root.option_add("*TCombobox*Listbox.background", PANEL)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, rowheight=24)
        style.configure("Treeview.Heading", background=BG, foreground=MUTED)
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=PANEL)

    def card(self, parent, title: str):
        frame = ttk.Frame(parent, style="Card.TFrame", padding=14)
        frame.pack(fill="x", pady=(0, 10))
        ttk.Label(frame, text=title, style="Card.TLabel", font=("sans-serif", 11, "bold")).pack(anchor="w")
        return frame

    # --- pages ---------------------------------------------------------------
    def _home(self) -> None:
        page = self.pages["home"]
        ttk.Label(page, text="Status", style="H.TLabel").pack(anchor="w")
        self.home_rows = {}
        grid = ttk.Frame(page)
        grid.pack(fill="x", pady=8)
        for i, (key, label) in enumerate((("game", "Game files"), ("lift-ppu", "PPU code lift"),
                                          ("lift-spu", "SPU program lift"), ("build", "Game build"))):
            ttk.Label(grid, text=label, width=22).grid(row=i, column=0, sticky="w", pady=3)
            value = ttk.Label(grid, text="")
            value.grid(row=i, column=1, sticky="w")
            self.home_rows[key] = value
        buttons = ttk.Frame(page)
        buttons.pack(fill="x", pady=16)
        self.prepare_button = ttk.Button(buttons, text="Prepare game (lift + build)", style="Big.TButton",
                                         command=lambda: self.start("all", self._do_all))
        self.prepare_button.pack(side="left")
        self.play_button = ttk.Button(buttons, text="Play", style="Big.TButton", command=self.play)
        self.play_button.pack(side="left", padx=10)
        ttk.Label(page, text=(
            "First time: on the Game tab choose the game folder, the 1.10 update and the decrypted EBOOT.ELF, then \"Prepare game\".\n"
            "The lift and build run once; after an update only the steps whose inputs changed run again."),
            style="Hint.TLabel", justify="left").pack(anchor="w")
        self.home_fps = ttk.Label(page, text="", style="H.TLabel")
        self.home_fps.pack(anchor="w", pady=10)

    def _game(self) -> None:
        page = self.pages["game"]
        c = self.card(page, "Game folder (the one containing PS3_GAME)")
        self.game_var = tk.StringVar(value=self.settings.game_root)
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=6)
        ttk.Entry(row, textvariable=self.game_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Choose…", command=self.pick_game).pack(side="left", padx=6)
        self.game_info = ttk.Label(c, text="", style="Card.TLabel")
        self.game_info.pack(anchor="w")

        c = self.card(page, f"Installed 1.10 update (RPCS3: dev_hdd0/game/{game.TITLE_ID})")
        self.update_var = tk.StringVar(value=self.settings.update_dir)
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=6)
        ttk.Entry(row, textvariable=self.update_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Find", command=self.find_update).pack(side="left", padx=6)
        ttk.Button(row, text="Choose…", command=self.pick_update).pack(side="left")
        self.update_info = ttk.Label(c, text="", style="Card.TLabel", wraplength=900, justify="left")
        self.update_info.pack(anchor="w")

        c = self.card(page, "Decrypted EBOOT.ELF (version 1.10)")
        self.elf_var = tk.StringVar(value=self.settings.eboot_elf)
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=6)
        ttk.Entry(row, textvariable=self.elf_var).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Choose…", command=self.pick_elf).pack(side="left", padx=6)
        self.elf_info = ttk.Label(c, text="", style="Card.TLabel", wraplength=900, justify="left")
        self.elf_info.pack(anchor="w")
        ttk.Label(c, text=(
            "The game's EBOOT.BIN is encrypted. In RPCS3: Utilities > Decrypt PS3 Binaries, choose the EBOOT.BIN of "
            f"the 1.10 update ({game.TITLE_ID}). The game's files never leave this computer."),
            style="Card.TLabel", foreground=MUTED, wraplength=900, justify="left").pack(anchor="w", pady=(6, 0))
        ttk.Button(page, text="Check and save", command=self.save_game).pack(anchor="w")

    def _build(self) -> None:
        page = self.pages["build"]
        c = self.card(page, "Steps")
        for label, key, fn in (("Lift PPU", "lift-ppu", pipeline.lift_ppu), ("Lift SPU", "lift-spu", pipeline.lift_spu),
                               ("Build", "build", pipeline.build), ("All in order", "all", pipeline.build_all)):
            row = ttk.Frame(c, style="Card.TFrame")
            row.pack(fill="x", pady=3)
            ttk.Button(row, text=label, width=16,
                       command=lambda k=key, f=fn: self.start(k, lambda job: f(job, self.settings, force=self.force_var.get()))
                       ).pack(side="left")
            state = ttk.Label(row, text="", style="Card.TLabel")
            state.pack(side="left", padx=10)
            if key in self.home_rows:
                setattr(self, f"build_state_{key.replace('-', '_')}", state)
        self.force_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(c, text="Run again even if nothing changed", variable=self.force_var, style="Card.TCheckbutton").pack(anchor="w", pady=(8, 0))

        c = self.card(page, "Build settings")
        grid = ttk.Frame(c, style="Card.TFrame")
        grid.pack(fill="x")
        ttk.Label(grid, text="Parallel jobs (0 = auto)", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.jobs_var = tk.IntVar(value=self.settings.build_jobs)
        ttk.Spinbox(grid, from_=0, to=64, textvariable=self.jobs_var, width=6).grid(row=0, column=1, sticky="w", padx=8)
        self.jobs_hint = ttk.Label(grid, text="", style="Card.TLabel", foreground=MUTED)
        self.jobs_hint.grid(row=0, column=2, sticky="w")
        ttk.Label(grid, text="Lift optimization", style="Card.TLabel").grid(row=1, column=0, sticky="w", pady=4)
        self.opt_var = tk.StringVar(value=self.settings.optimize)
        ttk.Combobox(grid, textvariable=self.opt_var, values=["O1", "O2"], width=6, state="readonly"
                     ).grid(row=1, column=1, sticky="w", padx=8)
        ttk.Label(grid, text="O2 is faster in game, but the build takes longer and needs more RAM", style="Card.TLabel",
                  foreground=MUTED).grid(row=1, column=2, sticky="w")
        self.shadow_var = tk.BooleanVar(value=self.settings.shadow_stack)
        ttk.Checkbutton(grid, text="Game backtraces on crashes (shadow stack; slightly slower)",
                        variable=self.shadow_var, style="Card.TCheckbutton").grid(row=2, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Button(c, text="Save settings", command=self.save_build_settings).pack(anchor="w", pady=(6, 0))

    def _play(self) -> None:
        page = self.pages["play"]
        c = self.card(page, "Graphics")
        grid = ttk.Frame(c, style="Card.TFrame")
        grid.pack(fill="x")
        ttk.Label(grid, text="Renderer", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.renderer_var = tk.StringVar(value=RENDERERS.get(self.settings.renderer, RENDERERS["vulkan"]))
        ttk.Combobox(grid, textvariable=self.renderer_var, values=list(RENDERERS.values()), width=48,
                     state="readonly").grid(row=0, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(grid, text="Resolution", style="Card.TLabel").grid(row=1, column=0, sticky="w")
        self.res_var = tk.StringVar(value=self.settings.resolution)
        ttk.Combobox(grid, textvariable=self.res_var, values=RESOLUTIONS, width=12).grid(row=1, column=1, sticky="w", padx=8, pady=3)
        self.fullscreen_var = tk.BooleanVar(value=self.settings.fullscreen)
        ttk.Checkbutton(grid, text="Fullscreen", variable=self.fullscreen_var, style="Card.TCheckbutton").grid(row=2, column=1, sticky="w", padx=8)

        c = self.card(page, "Advanced: extra environment variables for the game (KEY=VALUE, one per line)")
        self.env_text = tk.Text(c, height=5, bg=BG, fg=FG, insertbackground=FG, relief="flat", font=("monospace", 9))
        self.env_text.insert("1.0", self.settings.extra_env)
        self.env_text.pack(fill="x", pady=6)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=6)
        ttk.Button(row, text="Save", command=self.save_play_settings).pack(side="left")
        ttk.Button(row, text="Play", style="Big.TButton", command=self.play).pack(side="left", padx=10)
        ttk.Button(row, text="Open logs folder", command=lambda: self.open_folder(paths.runs_dir())).pack(side="left")
        self.play_live = ttk.Label(page, text="", style="H.TLabel")
        self.play_live.pack(anchor="w", pady=10)

    def _tests(self) -> None:
        page = self.pages["tests"]
        c = self.card(page, "Tests")
        for name, label in checks.TESTS.items():
            row = ttk.Frame(c, style="Card.TFrame")
            row.pack(fill="x", pady=2)
            ttk.Button(row, text="Run", width=10, command=lambda n=name: self.start(f"test-{n}", lambda job, n=n: self._do_test(job, n))
                       ).pack(side="left")
            ttk.Label(row, text=label, style="Card.TLabel").pack(side="left", padx=10)
        row = ttk.Frame(c, style="Card.TFrame")
        row.pack(fill="x", pady=(10, 0))
        ttk.Label(row, text="Game test duration (s)", style="Card.TLabel").pack(side="left")
        self.test_seconds_var = tk.IntVar(value=self.settings.test_seconds)
        ttk.Spinbox(row, from_=20, to=1800, increment=10, textvariable=self.test_seconds_var, width=6).pack(side="left", padx=8)
        ttk.Button(row, text="All system and runtime tests",
                   command=lambda: self.start("tests-quick", lambda job: [self._do_test(job, n) for n in ("system", "smoke-null", "smoke-vulkan")])
                   ).pack(side="left", padx=10)
        tree_frame = ttk.Frame(page)
        tree_frame.pack(fill="both", expand=True)
        self.results = ttk.Treeview(tree_frame, columns=("state", "name", "detail"), show="headings", height=12)
        for col, title, width in (("state", "", 60), ("name", "Check", 220), ("detail", "Details", 760)):
            self.results.heading(col, text=title)
            self.results.column(col, width=width, anchor="w", stretch=col == "detail")
        for tag, color in (("ok", OK_FG), ("warn", WARN_FG), ("bad", BAD_FG)):
            self.results.tag_configure(tag, foreground=color)
        self.results.pack(fill="both", expand=True)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=6)
        ttk.Button(row, text="Clear", command=lambda: self.results.delete(*self.results.get_children())).pack(side="left")
        ttk.Button(row, text="Save diagnostics (zip)",
                   command=lambda: self.start("export", lambda job: checks.export_diagnostics(job, self.settings))).pack(side="left", padx=6)
        ttk.Button(row, text="Open diagnostics folder",
                   command=lambda: self.open_folder(paths.data_dir() / "diagnostics")).pack(side="left")

    def _update(self) -> None:
        page = self.pages["update"]
        c = self.card(page, "Version")
        self.version_info = ttk.Label(c, text="", style="Card.TLabel", justify="left")
        self.version_info.pack(anchor="w", pady=4)
        grid = ttk.Frame(c, style="Card.TFrame")
        grid.pack(fill="x")
        ttk.Label(grid, text="Channel", style="Card.TLabel").grid(row=0, column=0, sticky="w")
        self.channel_var = tk.StringVar(value=CHANNELS.get(self.settings.update_channel, CHANNELS["stable"]))
        ttk.Combobox(grid, textvariable=self.channel_var, values=list(CHANNELS.values()), state="readonly", width=32
                     ).grid(row=0, column=1, sticky="w", padx=8)
        self.autocheck_var = tk.BooleanVar(value=self.settings.check_updates_on_start)
        ttk.Checkbutton(grid, text="Check on start", variable=self.autocheck_var, style="Card.TCheckbutton",
                        command=self.save_update_settings).grid(row=1, column=0, columnspan=2, sticky="w", pady=4)
        row = ttk.Frame(page)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Check now", command=lambda: self.start("update-check", self._check_update)).pack(side="left")
        self.install_button = ttk.Button(row, text="Install and restart", state="disabled",
                                         command=lambda: self.start("update-install", self._install_update))
        self.install_button.pack(side="left", padx=6)
        ttk.Button(row, text="Roll back to the previous version", command=self.rollback).pack(side="left")
        self.notes = tk.Text(page, height=16, bg=PANEL, fg=FG, relief="flat", wrap="word")
        self.notes.pack(fill="both", expand=True, pady=6)
        ttk.Label(page, text=(
            "Most updates are small: only the launcher and the port's sources, a few hundred KB, kept in the data "
            "folder next to the AppImage's own. The whole AppImage is downloaded only when the toolchain or the "
            "runtime changes. The game's lift and build stay; after an update only the steps whose inputs changed "
            "run again."), style="Hint.TLabel", wraplength=1000,
            justify="left").pack(anchor="w")

    # --- state ---------------------------------------------------------------
    def refresh(self) -> None:
        s = self.settings
        if s.game_root and s.eboot_elf:
            self.home_rows["game"].configure(text=f"{Path(s.game_root).name} · {Path(s.eboot_elf).name}", foreground=OK_FG)
        else:
            self.home_rows["game"].configure(text="not chosen (Game tab)", foreground=WARN_FG)
        try:
            states = pipeline.status(s)
        except Exception as exc:  # noqa: BLE001
            states = {}
            self.log(f"Status unavailable: {exc}")
        for key in ("lift-ppu", "lift-spu", "build"):
            text, color = STATE_TEXT.get(states.get(key, "missing"))
            self.home_rows[key].configure(text=text, foreground=color)
            label = getattr(self, f"build_state_{key.replace('-', '_')}", None)
            if label:
                label.configure(text=text, foreground=color)
        built = states.get("build") in ("ok", "stale") and pipeline.executable().exists()
        self.play_button.configure(state="normal" if built else "disabled")
        self.jobs_hint.configure(text=f"auto: {pipeline.default_jobs()} (from free RAM)")
        where = paths.appimage_file() or paths.source_root()
        self.version_info.configure(text=(
            f"DivineBlade {__version__}\nps3recomp {pipeline.read_pin()['commit'][:12]}\n{where}"))

    def log(self, line: str) -> None:
        self.events.put(("log", line))

    def pump(self) -> None:
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log":
                    self.log_text.insert("end", value + "\n")
                    if int(self.log_text.index("end-1c").split(".")[0]) > 5000:
                        self.log_text.delete("1.0", "1000.0")
                    self.log_text.see("end")
                elif kind == "progress":
                    fraction, text = value
                    self.progress["value"] = fraction
                    self.status_var.set(text)
                elif kind == "milestone":
                    self.status_var.set(f"Game: {value}")
                elif kind == "fps":
                    text = f"{value:.1f} fps"
                    self.home_fps.configure(text=text)
                    self.play_live.configure(text=text)
                elif kind == "check":
                    check = value
                    tag = {True: "ok", False: "bad", None: "warn"}[check.ok]
                    mark = {True: "OK", False: "FAIL", None: "WARN"}[check.ok]
                    self.results.insert("", "end", values=(mark, check.name, check.detail), tags=(tag,))
                elif kind == "done":
                    name, error = value
                    self.job = None
                    self.cancel_button.configure(state="disabled")
                    self.prepare_button.configure(state="normal")
                    if error:
                        self.status_var.set(f"{name}: {error}")
                        if name not in ("update-check-quiet",):
                            messagebox.showerror("DivineBlade", error)
                    elif name != "update-check-quiet":
                        self.status_var.set(f"{name}: done")
                        self.progress["value"] = 1.0
                    self.refresh()
                elif kind == "release":
                    self.show_release(value)
                elif kind == "restart":
                    self.root.destroy()
                    updater.restart()
        except queue.Empty:
            pass
        self.root.after(100, self.pump)

    # --- jobs ----------------------------------------------------------------
    def start(self, name: str, fn, quiet: bool = False) -> None:
        if self.job:
            if not quiet:
                messagebox.showinfo("DivineBlade", "Another job is running. Wait for it or cancel it.")
            return
        job = Job(log=self.log, log_file=paths.data_dir() / "launcher.log")
        job.progress = lambda fraction, text: self.events.put(("progress", (fraction, text)))
        self.job = job
        self.cancel_button.configure(state="normal")
        self.prepare_button.configure(state="disabled")
        self.progress["value"] = 0
        if not quiet:
            self.status_var.set(f"{name}…")
        label = f"{name}-quiet" if quiet else name

        def worker():
            error = None
            try:
                fn(job)
            except Cancelled:
                error = "Cancelled."
            except (StepFailed, game.GameError, updater.UpdateError) as exc:
                error = str(exc)
            except Exception as exc:  # noqa: BLE001
                error = f"Unexpected error: {exc}"
                job.log(traceback.format_exc())
            finally:
                job.close()
            self.events.put(("done", (label, error)))

        threading.Thread(target=worker, daemon=True).start()

    def cancel(self) -> None:
        if self.job:
            self.job.cancel()

    def _do_all(self, job: Job) -> None:
        pipeline.build_all(job, self.settings)

    def _do_test(self, job: Job, name: str) -> None:
        self.settings.test_seconds = int(self.test_seconds_var.get())
        job.log(f"=== {checks.TESTS[name]} ===")
        for check in checks.run_test(job, self.settings, name):
            self.events.put(("check", check))

    def play(self) -> None:
        self.save_play_settings()

        def go(job: Job):
            report = run.run_game(job, self.settings, on_event=lambda kind, value: self.events.put((kind, value)))
            job.log(f"Game ended (exit {report.exit_code}); furthest stage: {report.furthest()}")

        self.start("game", go)

    # --- settings ------------------------------------------------------------
    def pick_game(self) -> None:
        chosen = filedialog.askdirectory(title="Game folder (with PS3_GAME)")
        if chosen:
            self.game_var.set(chosen)
            self.save_game()

    def pick_elf(self) -> None:
        chosen = filedialog.askopenfilename(title="Decrypted EBOOT.ELF",
                                            filetypes=[("ELF", "*.elf *.ELF"), ("All files", "*")])
        if chosen:
            self.elf_var.set(chosen)
            self.save_game()

    def find_update(self) -> None:
        found = game.find_update_dirs()
        if not found:
            messagebox.showinfo("DivineBlade", f"No installed {game.TITLE_ID} update found in the RPCS3 folders. "
                                               "Choose it by hand.")
            return
        self.update_var.set(str(found[0]))
        self.save_game()

    def pick_update(self) -> None:
        chosen = filedialog.askdirectory(title=f"The {game.TITLE_ID} folder (with USRDIR) in RPCS3 dev_hdd0/game")
        if chosen:
            self.update_var.set(chosen)
            self.save_game()

    def save_game(self) -> None:
        try:
            if self.update_var.get():
                update = Path(self.update_var.get())
                update = update.parent if update.name == "USRDIR" else update
                sfo = game.check_update_dir(update)
                self.settings.update_dir = str(update)
                self.update_var.set(str(update))
                self.update_info.configure(text=f"Update version {sfo.get('APP_VER', '?')}", foreground=OK_FG)
                eboot = game.find_decrypted_eboot(update)
                if eboot and not self.elf_var.get():
                    self.elf_var.set(str(eboot))
            else:
                self.settings.update_dir = ""
            if self.game_var.get():
                root = game.find_game_root(Path(self.game_var.get()))
                sfo = game.check_game_root(root)
                self.settings.game_root = str(root)
                self.game_var.set(str(root))
                self.game_info.configure(text=f"{sfo.get('TITLE', '?')} · {sfo.get('TITLE_ID')} · version "
                                              f"{sfo.get('APP_VER', '?')}", foreground=OK_FG)
            if self.elf_var.get():
                info = game.inspect_elf(Path(self.elf_var.get()))
                self.settings.eboot_elf = str(info.path.resolve())
                if info.known:
                    self.elf_info.configure(text=f"Recognized: {game.TITLE_ID} {game.APP_VER} (SHA-256 {info.sha256[:16]}…)",
                                            foreground=OK_FG)
                else:
                    self.elf_info.configure(text=(f"Unknown version (SHA-256 {info.sha256}). The port is for "
                                                  f"{game.TITLE_ID} {game.APP_VER}; another version will most likely not work."),
                                            foreground=WARN_FG)
            self.settings.save()
        except game.GameError as exc:
            messagebox.showerror("DivineBlade", str(exc))
        self.refresh()

    def save_build_settings(self) -> None:
        self.settings.build_jobs = int(self.jobs_var.get())
        self.settings.optimize = self.opt_var.get()
        self.settings.shadow_stack = bool(self.shadow_var.get())
        self.settings.save()
        self.refresh()

    def save_play_settings(self) -> None:
        by_label = {v: k for k, v in RENDERERS.items()}
        self.settings.renderer = by_label.get(self.renderer_var.get(), "vulkan")
        self.settings.resolution = self.res_var.get()
        self.settings.fullscreen = bool(self.fullscreen_var.get())
        self.settings.extra_env = self.env_text.get("1.0", "end").strip()
        self.settings.save()

    def save_update_settings(self) -> None:
        by_label = {v: k for k, v in CHANNELS.items()}
        self.settings.update_channel = by_label.get(self.channel_var.get(), "stable")
        self.settings.check_updates_on_start = bool(self.autocheck_var.get())
        self.settings.save()

    # --- updates -------------------------------------------------------------
    def _check_update_quiet(self, job: Job) -> None:
        try:
            release = updater.check(self.settings.update_channel)
        except updater.UpdateError:
            return
        if release:
            self.events.put(("release", release))

    def _check_update(self, job: Job) -> None:
        self.save_update_settings()
        release = updater.check(self.settings.update_channel)
        self.events.put(("release", release))
        job.log(f"New version: {release.version}" if release else f"No version newer than {__version__}.")

    def show_release(self, release) -> None:
        self.pending_release = release
        self.notes.delete("1.0", "end")
        if release:
            self.update_banner.configure(text=f"Version {release.version} available ›")
            self.notes.insert("1.0", f"Version {release.version}{' (pre-release)' if release.prerelease else ''}\n"
                                     f"{release.summary}\n\n{release.notes}")
            self.install_button.configure(state="normal" if updater.can_self_update() else "disabled")
        else:
            self.update_banner.configure(text="")
            self.notes.insert("1.0", f"DivineBlade {__version__} is the latest version.")
            self.install_button.configure(state="disabled")

    def _install_update(self, job: Job) -> None:
        if not self.pending_release:
            raise updater.UpdateError("No version selected")
        updater.install(self.pending_release, job.progress)
        job.log("Updated; restarting the launcher.")
        self.events.put(("restart", None))

    def rollback(self) -> None:
        if messagebox.askyesno("DivineBlade", "Roll back to the previous version and restart the launcher?"):
            try:
                updater.rollback()
                self.root.destroy()
                updater.restart()
            except updater.UpdateError as exc:
                messagebox.showerror("DivineBlade", str(exc))

    # --- misc ----------------------------------------------------------------
    def toggle_log(self) -> None:
        if self.log_frame.winfo_ismapped():
            self.log_frame.pack_forget()
            self.log_toggle.configure(text="Show log")
        else:
            self.log_frame.pack(side="bottom", fill="x", before=self.notebook)
            self.log_toggle.configure(text="Hide log")

    def open_folder(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k not in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH")}
        try:
            subprocess.Popen(["xdg-open", str(folder)], env=env)
        except OSError:
            messagebox.showinfo("DivineBlade", str(folder))

    def on_close(self) -> None:
        if self.job and not messagebox.askyesno("DivineBlade", "A job is still running. Cancel it and close?"):
            return
        if self.job:
            self.job.cancel()
        self.root.destroy()


def main() -> int:
    root = tk.Tk()
    App(root)
    # CI opens the real window from the AppImage and closes it after a few seconds.
    selftest = os.environ.get("DIVINEBLADE_GUI_SELFTEST")
    if selftest:
        def finish():
            print("[divineblade] gui selftest ok", flush=True)
            root.destroy()

        root.after(int(float(selftest) * 1000), finish)
    root.mainloop()
    return 0
