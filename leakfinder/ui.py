"""Offline desktop review workspace."""

import argparse
import json
import os
import stat
import sys
import threading
import time
import tkinter as tk
import traceback
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import __version__
from .analysis import (
    cached_comparison,
    comparison_revision,
    save_comparison,
    update_comparison,
)
from .demo import demo_path, load_demo
from .distill_runtime import load as load_model
from .home import BG, INK, MUTED, NAV, NAV_ACTIVE, ORANGE, HandReview
from .mistakes import SCOPES, load_index, month_label
from .review_queue import guide_revision, latest_batch_rooms, remember_batch
from .storage import (
    connect,
    data_revision,
    import_file_with_source,
    initialize,
    profile,
    set_profile,
)

REPORTS = (
    ("Hand review", "home"),
    ("Mistakes by month", "month"),
    ("Top leaks", "Lines"),
    ("Your style vs the pool", "population"),
    ("Luck and variance", "Luck"),
)

STYLE_ACTIONS = {
    "OPEN": "open-raise",
    "THREEBET": "3-bet against an open",
    "BET_IP_VS_MISSED_FLOP_CB": "bet in position when the preflop raiser checks the flop",
    "OOP_RESPONSE_VS_IP_FLOP_STAB_AFTER_MISSED_CB": "fold to a flop stab when out of position",
    "BET_IP_VS_MISSED_TURN_CB": "bet in position when the flop bettor checks the turn",
    "OOP_RESPONSE_VS_IP_TURN_STAB_AFTER_MISSED_CB": "fold to a turn stab when out of position",
    "TURN_PROBE_AFTER_FLOP_CHECKBACK": "probe the turn after the flop checks through",
    "FOLD_TO_TURN_PROBE": "fold to a turn probe",
    "PFA_TURN_BARREL_AFTER_FLOP_CBET_CALLED": "fire a second barrel",
    "FOLD_TO_TURN_BARREL_AFTER_FLOP_CALL": "fold to a second barrel",
    "FOLD_TO_RIVER_PROBE": "fold to a river probe",
    "RIVER_BARREL": "fire a third barrel",
    "FOLD_TO_RIVER_BARREL_AFTER_FLOP_TURN_CALL": "fold to a third barrel",
    "RIVER_PROBE": "probe the river after the turn checks through",
}
HISTORY_EXTENSIONS = frozenset({".txt", ".xml", ".sql", ".pghembk", ".zip"})
ABOUT_TEXT = (
    "Leak Finder flags likely mistakes using built-in rules and a local model. "
    "It is not a solver. It stays silent when unsure, so it will miss some mistakes. "
    "Your hands never leave your computer."
)


def show_about(parent):
    return messagebox.showinfo("About PLO Hero Leak Finder", ABOUT_TEXT, parent=parent)


def first_run_notice(parent, directory):
    marker = directory / "about-acknowledged.txt"
    with suppress(OSError):
        if marker.read_text(encoding="utf-8").strip() == "1":
            return
    if show_about(parent) == messagebox.OK:
        with suppress(OSError):
            directory.mkdir(parents=True, exist_ok=True)
            marker.write_text("1\n", encoding="utf-8")


def hand_history_files(folder):
    """Find supported files in a folder tree without following directory links."""

    def walk_error(error):
        raise error

    for parent, directories, filenames in os.walk(folder, onerror=walk_error):
        root = Path(parent)
        directories[:] = sorted(
            (
                name
                for name in directories
                if not getattr((root / name).lstat(), "st_file_attributes", 0)
                & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ),
            key=str.casefold,
        )
        for name in sorted(filenames, key=str.casefold):
            path = root / name
            if path.suffix.lower() in HISTORY_EXTENSIONS and not path.is_symlink():
                yield path


def style_sentences(findings):
    for finding in findings:
        if finding.status == "Supported":
            action = STYLE_ACTIONS.get(finding.node)
            x, n, _, _ = finding.counts
            if action and n:
                direction = "more" if finding.gap > 0 else "less"
                yield (
                    f"You {action} {direction} often than the pool. "
                    f"{x / n:.1%} for you and {finding.expected:.1%} for the pool."
                )


def readonly(widget, content):
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", content)
    widget.configure(state="disabled")


def table(parent, cols, heights=10):
    outer = ttk.Frame(parent)
    outer.pack(fill="both", expand=True)
    tv = ttk.Treeview(
        outer,
        show="headings",
        columns=[k for k, _, _ in cols],
        height=heights,
        selectmode="browse",
    )
    scroll = ttk.Scrollbar(outer, orient="vertical", command=tv.yview)
    horiz = ttk.Scrollbar(outer, orient="horizontal", command=tv.xview)
    tv.configure(yscrollcommand=scroll.set, xscrollcommand=horiz.set)
    outer.columnconfigure(0, weight=1)
    outer.rowconfigure(0, weight=1)
    tv.grid(row=0, column=0, sticky="nsew")
    scroll.grid(row=0, column=1, sticky="ns")
    horiz.grid(row=1, column=0, sticky="ew")
    for k, title, w in cols:
        tv.heading(k, text=title, anchor="w")
        tv.column(
            k,
            width=w,
            minwidth=min(65, w),
            stretch=k in {"name", "context", "source"},
            anchor="w",
        )
    return tv


def open_library(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = connect(path)
    try:
        initialize(db)
    except Exception:
        db.close()
        raise
    return db


def prepare_startup(root, path):
    """Show startup while a worker opens and upgrades the library."""
    window = tk.Toplevel(root)
    window.title(f"PLO Hero Leak Finder · Starting · {__version__}")
    width, height = 510, 170
    x = (window.winfo_screenwidth() - width) // 2
    y = (window.winfo_screenheight() - height) // 2
    window.geometry(f"{width}x{height}+{x}+{y}")
    window.resizable(False, False)
    panel = ttk.Frame(window, padding=(24, 18))
    panel.pack(fill="both", expand=True)
    status = ttk.Label(
        panel, text="Starting PLO Hero Leak Finder…", font=("Segoe UI", 16, "bold")
    )
    status.pack(anchor="w")
    ttk.Label(
        panel,
        text="Opening the hand library. If it needs an upgrade, the app makes a backup first. "
        "Large libraries may take a minute or more.",
        wraplength=450,
        justify="left",
    ).pack(anchor="w", pady=(6, 12))
    progress = ttk.Progressbar(panel, mode="indeterminate")
    progress.pack(fill="x")
    finished = tk.BooleanVar(master=root)
    result = Queue()
    cancelled = False

    def request_close():
        nonlocal cancelled
        cancelled = True
        status.configure(text="Finishing library setup before closing…")

    def prepare():
        try:
            load_model()
            with closing(open_library(path)):
                pass
        except Exception as exc:
            result.put(exc)
        else:
            result.put(None)

    def poll():
        if result.empty():
            root.after(50, poll)
        else:
            finished.set(True)

    window.protocol("WM_DELETE_WINDOW", request_close)
    progress.start()
    threading.Thread(target=prepare, name="library-startup").start()
    root.after(50, poll)
    root.wait_variable(finished)
    finished = None  # Release the Tk variable here, before starting review workers.
    progress.stop()
    window.destroy()
    error = result.get_nowait()
    if error is not None:
        raise error
    return not cancelled


class Workspace:
    def __init__(self, root, path, start_demo=False):
        self.root, self.personal_path = root, Path(path).resolve()
        self.is_demo = start_demo
        self.path = (
            demo_path(self.personal_path) if self.is_demo else self.personal_path
        )
        self.db = open_library(self.path)
        self.busy = False
        self.mistake_index = None
        self.index_key = None
        self.scope_months = {}
        self.room_results = {}
        self.view = "home"
        self.jobs = Queue()
        self.room = tk.StringVar(value="Both")
        self.street = tk.StringVar(value="All streets")
        self.scope = tk.StringVar(value="All hands" if start_demo else "Last 5 sessions")
        self.status = tk.StringVar(value="Ready")
        self.hero_text = tk.StringVar()
        root.title(f"PLO Hero Leak Finder · {__version__}")
        width = max(860, min(1220, root.winfo_screenwidth() - 40))
        height = max(535, min(770, root.winfo_screenheight() - 95))
        root.geometry(f"{width}x{height}")
        root.minsize(860, 535)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Segoe UI", 10), background=BG, foreground=INK)
        style.configure(
            "Treeview", background="white", fieldbackground="white", rowheight=27
        )
        style.configure(
            "Treeview.Heading",
            background="#dce5ed",
            foreground=INK,
            font=("Segoe UI", 9, "bold"),
        )
        style.map(
            "Treeview",
            background=[("selected", "#d2e6f7")],
            foreground=[("selected", INK)],
        )
        style.configure("TButton", padding=(11, 6))
        style.configure(
            "Primary.TButton",
            background=ORANGE,
            foreground="#2e271f",
            font=("Segoe UI", 10, "bold"),
            borderwidth=0,
            padding=(16, 8),
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", "#dededa"), ("active", "#ffbc82")],
        )
        style.configure(
            "Review.TButton",
            background="#ffdfc0",
            foreground=INK,
            padding=(12, 5),
            borderwidth=0,
            font=("Segoe UI", 10, "bold"),
        )
        style.map("Review.TButton", background=[("active", "#ffd4ac")])
        self.make_menus()
        title = tk.Frame(root, bg="#213a50")
        title.pack(fill="x")
        brand = tk.Frame(title, bg=ORANGE, padx=17, pady=9)
        brand.pack(side="left")
        logo = tk.Canvas(brand, bg=ORANGE, width=34, height=32, highlightthickness=0)
        logo.pack(side="left", padx=(0, 9))
        logo.create_polygon(2, 7, 17, 2, 25, 25, 10, 30, fill="#385065")
        logo.create_rectangle(14, 4, 31, 28, fill="#ffead2", outline="#15293a", width=2)
        logo.create_polygon(22, 10, 26, 16, 22, 22, 18, 16, fill="#15293a")
        tk.Label(
            brand,
            text="PLO Hero Leak Finder",
            font=("Segoe UI", 16, "bold"),
            bg=ORANGE,
            fg=INK,
        ).pack(side="left")
        self.library_text = tk.StringVar()
        tk.Label(
            title,
            textvariable=self.library_text,
            font=("Segoe UI", 10),
            bg="#dbe5ed",
            fg=INK,
            padx=13,
            pady=4,
        ).pack(side="right", padx=16)
        shell = ttk.Frame(root)
        shell.pack(fill="both", expand=True)
        nav = tk.Frame(shell, bg=NAV, width=182)
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        self.nav_items = {}

        def nav_section(label):
            tk.Label(
                nav,
                text=label.upper(),
                bg=NAV,
                fg=MUTED,
                font=("Segoe UI", 8, "bold"),
                anchor="w",
                padx=16,
            ).pack(fill="x", pady=(12, 4))

        def navitem(label, cmd):
            band = tk.Frame(nav, bg=NAV)
            band.pack(fill="x")
            marker = tk.Frame(band, bg=NAV, width=3)
            marker.pack(side="left", fill="y")
            b = tk.Button(
                band,
                text=label,
                command=cmd,
                bg=NAV,
                fg=INK,
                activebackground=NAV_ACTIVE,
                activeforeground=INK,
                relief="flat",
                bd=0,
                font=("Segoe UI", 10),
                anchor="w",
                padx=13,
                pady=3,
                highlightthickness=0,
            )
            b.pack(fill="x")
            self.nav_items[label] = b, marker

        nav_section("Review")
        for title, dimension in REPORTS:
            navitem(title, lambda d=dimension: self.explore(d))
        self.container = ttk.Frame(shell, padding=(18, 12))
        self.container.pack(fill="both", expand=True)
        bar = ttk.Frame(self.container)
        bar.pack(fill="x")
        self.heading = tk.StringVar(value="Hands to review")
        ttk.Label(bar, textvariable=self.heading, font=("Segoe UI", 20, "bold")).pack(
            side="left"
        )
        ttk.Label(self.container, textvariable=self.hero_text, foreground=MUTED).pack(
            anchor="w", pady=(3, 12)
        )
        controls = ttk.Frame(self.container)
        controls.pack(fill="x", pady=(0, 10))
        ttk.Label(controls, text="Room").pack(side="left")
        self.room_box = ttk.Combobox(
            controls,
            textvariable=self.room,
            values=("Both", "CoinPoker", "iPoker"),
            state="readonly",
            width=13,
        )
        self.room_box.pack(side="left", padx=(6, 16))
        self.room_box.bind("<<ComboboxSelected>>", self.change_room)
        self.street_controls = ttk.Frame(controls)
        ttk.Label(self.street_controls, text="Street").pack(side="left")
        self.street_box = ttk.Combobox(
            self.street_controls,
            textvariable=self.street,
            values=("All streets", "Preflop", "Flop", "Turn", "River"),
            state="readonly",
            width=12,
        )
        self.street_box.pack(side="left", padx=6)
        self.street_box.bind(
            "<<ComboboxSelected>>", lambda _: self.paint_review()
        )
        self.scope_controls = ttk.Frame(controls)
        ttk.Label(self.scope_controls, text="Hands").pack(side="left")
        self.scope_box = ttk.Combobox(
            self.scope_controls, textvariable=self.scope, values=SCOPES,
            state="readonly", width=19,
        )
        self.scope_box.pack(side="left", padx=6)
        self.scope_box.bind("<<ComboboxSelected>>", lambda _: self.paint_review())
        self.notice = tk.StringVar()
        self.notice_label = ttk.Label(
            self.container, textvariable=self.notice, foreground=INK, wraplength=650
        )
        self.footer = ttk.Frame(self.container)
        self.footer.pack(side="bottom", fill="x", pady=(7, 0))
        ttk.Separator(self.footer).pack(fill="x", pady=(0, 5))
        ttk.Label(
            self.footer, textvariable=self.status, foreground=MUTED, wraplength=680
        ).pack(anchor="w")
        self.body = ttk.Frame(self.container)
        self.body.pack(fill="both", expand=True)
        self.home = HandReview(self.body, self.open_item)
        self.month_view = ttk.Frame(self.body)
        self.month_table = table(self.month_view, [
            ("month", "Month", 180), ("hands", "Hands played", 145),
            ("mistakes", "Mistakes per 100 hands", 220),
        ])
        self.month_empty = ttk.Label(self.month_view, text="No dated hands for this room.")
        self.population = ttk.Frame(self.body)
        ttk.Label(self.population, text="A difference in style is not a mistake.").pack(anchor="w")
        self.population_text = tk.StringVar()
        ttk.Label(self.population, textvariable=self.population_text, wraplength=730,
                  justify="left").pack(anchor="w", pady=(16, 0))
        self.show_view("home")
        self.update_profile()
        self.refresh()
        self.poll_timer = self.root.after(70, self.poll)

    def make_menus(self):
        bar = tk.Menu(self.root)
        self.menu = bar

        def add_menu(title, entries):
            menu = tk.Menu(bar, tearoff=False)
            for label, callback in entries:
                if label is None:
                    menu.add_separator()
                else:
                    menu.add_command(label=label, command=callback)
            bar.add_cascade(label=title, menu=menu)
            return menu

        add_menu(
            "Library",
            [
                ("My hands", lambda: self.switch_library(False)),
                ("HeroDemo", lambda: self.switch_library(True)),
            ],
        )
        self.import_menu = add_menu(
            "Import",
            [
                ("Import files…", self.choose_files),
                ("Import folder…", self.choose_folder),
                (None, None),
                ("Import history", self.diagnostics),
            ],
        )
        add_menu("Player", [("Personal Hero aliases…", self.personal_hero)])
        self.reports_menu = add_menu(
            "Reports", [(name, lambda d=dimension: self.explore(d)) for name, dimension in REPORTS]
        )
        self.help_menu = add_menu("Help", [("About", lambda: show_about(self.root))])
        self.root.configure(menu=bar)
        self.root.bind("<Control-o>", lambda _: self.choose_files())

    def show_view(self, view):
        views = {"home": self.home, "month": self.month_view, "population": self.population}
        if view not in views:
            return
        self.view = view
        for widget in views.values():
            widget.pack_forget()
        self.scope_controls.pack_forget()
        self.street_controls.pack_forget()
        if view == "home":
            self.street_controls.pack(side="left")
            self.scope_controls.pack(side="left", padx=(12, 0))
        views[view].pack(fill="both", expand=True)
        active = next(label for label, dimension in REPORTS if dimension == view)
        self.heading.set(active)
        for label, (button, marker) in self.nav_items.items():
            button.configure(bg="#ffd7ae" if label == active else NAV)
            marker.configure(bg=INK if label == active else NAV)
        if view == "month":
            self.paint_months()
        elif view == "population":
            self.paint_population()

    def change_room(self, _event=None):
        self.update_scopes()
        self.paint_review()
        if self.view == "month":
            self.paint_months()
        elif self.view == "population":
            self.paint_population()

    def import_notice(self, text):
        self.notice.set(text)
        self.notice_label.pack_forget()
        if text:
            self.notice_label.pack(before=self.body, fill="x", pady=(0, 8))

    def open_item(self, item):
        if self.busy:
            return
        from .table_ui import open_table

        return open_table(self.root, self.path, item.hand, item.ref, hero=item.hero)

    def explore(self, dimension):
        if self.busy:
            return
        if dimension in {"home", "month", "population"}:
            self.show_view(dimension)
        elif dimension == "Lines":
            from .line_ui import LineWindow

            return LineWindow(self.root, self.path, self.room.get())
        elif dimension == "Luck":
            from .luck_ui import LuckWindow

            return LuckWindow(self.root, self.path, self.room.get())

    def switch_library(self, demo, refresh=True):
        if self.busy:
            return False
        if self.is_demo != demo:
            path = demo_path(self.personal_path) if demo else self.personal_path
            db = open_library(path)
            self.db.close()
            self.db, self.path, self.is_demo = db, path, demo
            self.room.set("Both")
            self.street.set("All streets")
            self.scope.set("All hands" if demo else "Last 5 sessions")
            self.mistake_index = self.index_key = None
            self.room_results.clear()
            self.home.show_recurring = False
            self.home.clear("Finding mistakes…")
            self.import_notice("")
            self.show_view("home")
            self.update_profile()
        if refresh:
            self.refresh()
        return True

    def personal_hero(self):
        if self.switch_library(False, refresh=False):
            self.choose_hero()

    def update_profile(self):
        aliases = profile(self.db)
        self.library_text.set(
            "Library   /   HeroDemo sample"
            if self.is_demo
            else "Library   /   My hands"
        )
        self.hero_text.set(
            "Active player    HeroDemo   ·   Sanitized sample hands"
            if self.is_demo
            else "Active player    "
            + "    |    ".join(
                f"{r}  ·  " + (", ".join(names) or "choose alias")
                for r, names in aliases.items()
            )
        )

    def work(self, fn, done):
        if self.busy:
            return
        self.busy = True
        self.room_box.configure(state="disabled")
        self.street_box.configure(state="disabled")
        self.scope_box.configure(state="disabled")
        for label in ("Library", "Import", "Player", "Reports"):
            self.menu.entryconfigure(label, state="disabled")
        current_path = self.path

        def run():
            try:
                with_db = connect(current_path)
                try:
                    result = fn(with_db)
                finally:
                    with_db.close()
                self.jobs.put(("done", done, result))
            except Exception as exc:  # noqa: BLE001 - deliver worker failures to Tk
                self.jobs.put(("error", str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def poll(self):
        try:
            while True:
                msg = self.jobs.get_nowait()
                if msg[0] == "progress":
                    self.status.set(msg[1])
                    if self.view == "home" and self.home.current is None:
                        self.home.summary.set(msg[1])
                    continue
                self.busy = False
                self.room_box.configure(state="readonly")
                self.street_box.configure(state="readonly")
                self.scope_box.configure(state="readonly")
                for label in ("Library", "Import", "Player", "Reports"):
                    self.menu.entryconfigure(label, state="normal")
                if msg[0] == "error":
                    self.status.set("Operation failed · " + msg[1])
                    if self.view == "home":
                        self.home.clear("The analysis could not finish. " + msg[1])
                    elif self.view == "population":
                        self.population_text.set("Could not compare your play with the pool. " + msg[1])
                else:
                    msg[1](msg[2])
        except Empty:
            pass
        self.poll_timer = self.root.after(70, self.poll)

    def close(self):
        self.root.after_cancel(self.poll_timer)
        self.db.close()

    def choose_files(self):
        if self.busy:
            return
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="Import completed hand histories",
            filetypes=[
                ("Hand histories", "*.txt *.xml *.pghembk *.sql *.zip"),
                ("All files", "*.*"),
            ],
        )
        if paths:
            self.import_paths(paths)

    def choose_folder(self):
        if self.busy:
            return
        folder = filedialog.askdirectory(
            parent=self.root, title="Select a folder of completed hand histories"
        )
        if not folder:
            return
        self.import_paths(hand_history_files(folder))

    def import_paths(self, paths):
        if not self.switch_library(False, refresh=False):
            return
        self.show_view("home")
        if self.mistake_index is None:
            self.home.clear("Reading the selected files…")
        self.import_notice("")
        previous_status = self.status.get()
        self.status.set("Checking the selected files…")

        def run(db):
            before = data_revision(db)
            sources, failures = [], []
            totals = {}
            files = list(paths)
            last_progress = 0.0
            for index, path in enumerate(files, 1):
                current = f"File {index:,} of {len(files):,} · {Path(path).name}"
                try:
                    now = time.monotonic()
                    if now - last_progress >= 0.1 or index == len(files):
                        self.jobs.put(("progress", current))
                        last_progress = now
                    counts, source_id = import_file_with_source(
                        db,
                        path,
                        lambda n, label=current: self.jobs.put(
                            ("progress", f"{label} · {n:,} source hands read")
                        ),
                    )
                    if counts.get("new hands"):
                        sources.append(source_id)
                    for key, value in counts.items():
                        totals[key] = totals.get(key, 0) + value
                except Exception as exc:  # noqa: BLE001 - isolate each file in a batch
                    failures.append(f"{Path(path).name} · {exc}")
            remember_batch(db, sources, after_revision=before)
            return bool(sources), totals, failures, len(files)

        def done(result):
            added, totals, failures, file_count = result
            if added:
                self.home.show_recurring = False
                self.scope.set("Last 5 sessions")
                self.room.set("Both")
                self.street.set("All streets")
                msg = "Import complete    " + "   ·   ".join(
                    f"{n:,} {key}" for key, n in totals.items()
                )
            elif totals:
                msg = "No new hands. " + "   ·   ".join(
                    f"{n:,} {key}" for key, n in totals.items()
                )
            elif not file_count:
                msg = "No supported hand histories were found in this folder or its subfolders."
            else:
                msg = "Import failed. Showing the previous library selection."
            if failures:
                msg += f"   ·   {len(failures)} failed file(s)"
                self.show_import_errors(failures)
            self.import_notice(msg)
            aliases = profile(self.db)
            if not added and self.index_key == self.library_key(self.db):
                self.status.set(previous_status)
            elif added and any(not aliases[r] for r in latest_batch_rooms(self.db)):
                self.home.clear("Select your Hero screen name to see your mistakes.")
                self.choose_hero()
            else:
                self.refresh(prepare=added)

        self.work(run, done)

    def choose_hero(self):
        if self.busy:
            return
        win = tk.Toplevel(self.root)
        win.title("Hero screen names")
        win.transient(self.root)
        win.grab_set()
        box = ttk.Frame(win, padding=18)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text="Hero screen names", font=("Georgia", 17)).pack(anchor="w")
        ttk.Label(
            box,
            text="Enter one exact alias per line for each room. Only hands with one matching Hero are analyzed.",
            wraplength=520,
        ).pack(anchor="w", pady=6)
        saved = profile(self.db)
        inputs = {}
        for room in saved:
            ttk.Label(box, text=room, font=("Segoe UI", 11, "bold")).pack(
                anchor="w", pady=(9, 3)
            )
            hints = [
                r[0]
                for r in self.db.execute(
                    "SELECT hint,count(*) n FROM hands WHERE room=? AND hint<>'' GROUP BY hint ORDER BY n DESC LIMIT 30",
                    (room,),
                )
            ]
            widget = tk.Text(box, height=3, width=60, font=("Segoe UI", 10))
            widget.pack(fill="x")
            initial = saved[room] or (hints if len(hints) == 1 else [])
            widget.insert("1.0", "\n".join(initial))
            inputs[room] = widget
            if hints:
                select = ttk.Combobox(box, values=hints, state="readonly")
                select.set("Choose a detected name")
                select.pack(fill="x")

                def add(_, combo=select, entry=widget):
                    vals = entry.get("1.0", "end-1c").splitlines()
                    if combo.get() not in vals:
                        entry.insert("end", ("\n" if vals else "") + combo.get())

                select.bind("<<ComboboxSelected>>", add)

        def save():
            set_profile(
                self.db,
                {
                    r: [
                        s.strip() for s in w.get("1.0", "end").splitlines() if s.strip()
                    ]
                    for r, w in inputs.items()
                },
            )
            win.destroy()
            self.update_profile()
            self.refresh(prepare=True)

        ttk.Button(
            box, text="Apply Hero selection", style="Primary.TButton", command=save
        ).pack(anchor="e", pady=(12, 0))
        win.protocol("WM_DELETE_WINDOW", lambda: (win.destroy(), self.refresh()))

    @staticmethod
    def library_key(db):
        names = tuple(tuple(row) for row in db.execute(
            "SELECT room,name FROM aliases ORDER BY room,name"
        ))
        return data_revision(db), names

    def refresh(self, *, prepare=False):
        if self.busy:
            return
        if not self.is_demo and not prepare and self.index_key == self.library_key(self.db):
            self.paint_review()
            return
        self.home.clear("Finding mistakes…")
        self.status.set("Checking the hand review index…")
        demo = self.is_demo

        def read(db):
            if demo:
                load_demo(db)
            key = self.library_key(db)

            def progress(n):
                self.jobs.put(("progress", f"Checking for mistakes · {n:,} hands checked"))

            def workload(n):
                if n:
                    self.jobs.put(("progress", f"Checking {n:,} hands for mistakes…"))

            index = load_index(db, guide_revision(key), progress, workload)
            warnings = self.prepare_reports(db) if prepare and any(index.played.values()) else ()
            splash_count = db.execute("SELECT count(*) FROM splash_hands").fetchone()[0]
            return key, index, warnings, splash_count

        def done(result):
            self.index_key, self.mistake_index, warnings, self.splash_count = result
            self.room_results.clear()
            self.update_scopes()
            self.paint_review()
            if self.view == "month":
                self.paint_months()
            if warnings:
                self.import_notice(self.notice.get() + "\n" + "\n".join(warnings))

        self.work(read, done)

    def prepare_reports(self, db):
        from . import luck
        from .line_ui import top_spots

        def progress(label, n):
            self.jobs.put(("progress", f"Preparing {label} · {n:,} hands checked"))

        def style():
            key = self.library_key(db)
            self.read_style(db, "Both", key)

        steps = (
            ("Top leaks", lambda: top_spots(db, "Both", lambda n: progress("Top leaks", n))),
            ("Your style vs the pool", style),
            ("Luck and variance", lambda: (luck.refresh(db, lambda n: progress("Luck and variance", n)),
                                           luck.report(db))),
        )
        warnings = []
        for name, run in steps:
            self.jobs.put(("progress", f"Preparing {name}…"))
            try:
                run()
            except Exception as exc:
                warnings.append(f"Could not prepare {name}. {exc}")
        return warnings

    def update_scopes(self):
        months = self.mistake_index.room_months(self.room.get()) if self.mistake_index else ()
        self.scope_months = {month_label(m): m for m in sorted(months, reverse=True)}
        choices = (*SCOPES[:-1], *self.scope_months, SCOPES[-1])
        self.scope_box.configure(values=choices)
        if self.scope.get() not in choices:
            self.scope.set("All hands" if self.is_demo else "Last 5 sessions")

    def paint_review(self):
        if self.mistake_index is None:
            return
        index = self.mistake_index
        scope = self.scope_months.get(self.scope.get(), self.scope.get())
        room = self.room.get()
        flags, hands = index.select(room, scope, self.street.get())
        played = sum(n for r, n in index.played.items() if room in ("Both", r))
        imported = sum(n for r, n in index.imported.items() if room in ("Both", r))
        skipped = self.splash_count if room in ("Both", "CoinPoker") else 0
        if not imported:
            empty = "Import hand histories to look for mistakes."
        elif not played and imported == skipped:
            empty = "Only Splash pots were imported. Hand review skips these hands."
        elif not played:
            empty = "Choose your Hero screen name to review your hands."
        elif not hands:
            empty = "No hands were played in this selection."
        else:
            empty = "No mistakes flagged in this selection."
        self.home.paint(flags, hands, empty)
        status = f"{imported:,} imported hands   ·   {played:,} Hero hands in review"
        if skipped:
            status += f"   ·   {skipped:,} Splash {'pot' if skipped == 1 else 'pots'} excluded"
        self.status.set(status)

    def paint_months(self):
        rows = self.mistake_index.monthly(self.room.get()) if self.mistake_index else ()
        self.month_table.delete(*self.month_table.get_children())
        for month, hands, rate in rows:
            self.month_table.insert("", "end", values=(month_label(month), f"{hands:,}", f"{rate:.2f}"))
        if rows:
            self.month_empty.pack_forget()
        else:
            self.month_empty.pack(anchor="w")

    @staticmethod
    def read_style(db, room, key):
        high = db.execute("SELECT coalesce(max(id),0) FROM hands").fetchone()[0]
        revision = comparison_revision(room, key[0], high, key[1])
        cached = cached_comparison(db, room, revision)
        if cached is not None:
            return tuple(style_sentences(cached[0].values()))
        findings, eligible, total = update_comparison(db, room, revision)
        save_comparison(db, room, revision, {f.node: f for f in findings}, eligible, total)
        return tuple(style_sentences(findings))

    def paint_population(self):
        if self.busy:
            return
        room = self.room.get()
        key = self.library_key(self.db)
        cached = self.room_results.get(room)
        if cached and cached[0] == key:
            self.population_text.set("\n\n".join(cached[1]) or "No clear differences for this room yet.")
            return
        self.population_text.set("Comparing your play with the pool…")

        def done(sentences):
            self.room_results[room] = key, sentences
            self.population_text.set("\n\n".join(sentences) or "No clear differences for this room yet.")

        self.work(lambda db: self.read_style(db, room, key), done)

    def show_import_errors(self, failures):
        win = tk.Toplevel(self.root)
        win.title(f"Import details · {len(failures):,} failed files")
        box = ScrolledText(
            win, width=74, height=min(15, len(failures) + 1), wrap="word"
        )
        box.pack(fill="both", expand=True, padx=8, pady=8)
        readonly(box, "\n".join(failures))

    def diagnostics(self):
        win = tk.Toplevel(self.root)
        win.title("Local import details")
        win.geometry("760x480")
        text = ScrolledText(win, wrap="word", font=("Segoe UI", 10))
        text.pack(fill="both", expand=True)
        lines = [f"Local library   {self.path}", ""]
        for r in self.db.execute("SELECT * FROM imports ORDER BY id DESC"):
            lines.extend(
                [
                    r["path"],
                    ", ".join(
                        f"{v:,} {k}" for k, v in json.loads(r["summary"]).items()
                    ),
                ]
            )
            for reason, n in self.db.execute(
                "SELECT reason,count(*) FROM rejected WHERE source=? GROUP BY reason ORDER BY count(*) DESC",
                (r["id"],),
            ):
                lines.append(f"    {n:,}   {reason}")
            lines.append("")
        readonly(text, "\n".join(lines))


def report_error(exc_type, error, tb, directory, root=None):
    heading = f"PLO Hero Leak Finder {__version__}"
    message = str(error) or exc_type.__name__
    log = directory / "errors.log"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        if log.exists() and log.stat().st_size >= 1024 * 1024:
            log.replace(log.with_suffix(".previous.log"))
        with log.open("a", encoding="utf-8") as stream:
            print(datetime.now().isoformat(timespec="seconds"), heading, file=stream)
            traceback.print_exception(exc_type, error, tb, file=stream)
        message += f"\n\nLocal error log\n{log}"
    except OSError:
        pass
    try:
        messagebox.showerror(heading, message, parent=root)
    except tk.TclError:
        if os.name == "nt":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, heading, 0x10)
        elif sys.stderr:
            print(message, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Offline PLO4 Hero Leak Finder")
    default = (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
        / "PLO Hero Leak Finder"
        / "library.sqlite3"
    )
    parser.add_argument(
        "--library", type=Path, help="Open the supplied personal SQLite library"
    )
    args = parser.parse_args()
    root = None
    try:
        root = tk.Tk()
        root.withdraw()
        root.report_callback_exception = lambda kind, err, tb: report_error(
            kind, err, tb, default.parent, root
        )
        path = (args.library or default).resolve()
        start_demo = args.library is None and not path.exists()
        if not prepare_startup(root, demo_path(path) if start_demo else path):
            root.destroy()
            return
        app = Workspace(root, path, start_demo=start_demo)
        try:
            root.deiconify()
            first_run_notice(root, default.parent)
            root.mainloop()
        finally:
            app.close()
    except Exception as exc:
        if root is not None:
            with suppress(tk.TclError):
                root.withdraw()
        try:
            report_error(type(exc), exc, exc.__traceback__, default.parent, root)
        finally:
            if root is not None:
                with suppress(tk.TclError):
                    root.destroy()
        raise SystemExit(1) from exc
