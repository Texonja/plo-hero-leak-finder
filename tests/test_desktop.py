"""Exercise desktop menus, profile isolation and source drill-through with real SQLite."""

import gc
import time
import tkinter as tk
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from leakfinder import __version__
from leakfinder.demo import demo_path
from leakfinder.review_queue import REVIEW_PAGE_SIZE
from leakfinder.storage import connect, profile, set_profile
from leakfinder.ui import (
    ABOUT_TEXT, REPORTS, Workspace, first_run_notice, main, open_library, prepare_startup,
)
from tests.test_library import original, repaired_session


def child_widgets(widget):
    for child in widget.winfo_children():
        yield child
        yield from child_widgets(child)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        # Release any prior closed test interpreter on its creating thread,
        # before the next test allocates objects in an import worker.
        gc.collect()
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.personal = Path(self.tmp.name) / "data" / "mine.sqlite3"
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda cls, exc, tb: self.errors.append(
            str(exc)
        )
        self.app = Workspace(self.root, self.personal, start_demo=True)
        self.addCleanup(self.app.close)
        self.wait()

    def wait(self):
        end = time.monotonic() + 30
        while self.app.busy and time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)
        self.root.update()
        self.assertFalse(self.app.busy, "background UI task failed to finish")
        self.assertFalse(
            self.app.status.get().startswith("Operation failed"), self.app.status.get()
        )
        self.assertEqual(self.errors, [])


    def test_luck_report_filters_and_chart_on_herodemo(self):
        report = self.app.explore("Luck")

        def wait_report():
            end = time.monotonic() + 20
            while report.busy and time.monotonic() < end:
                self.root.update()
                time.sleep(0.01)
            self.root.update()
            self.assertFalse(report.busy, report.status.get())
            self.assertEqual(self.errors, [])

        try:
            wait_report()
            self.assertEqual(report.result["hands"], 640)
            self.assertEqual(report.result["excluded"]["Selected teaching examples"], 4)
            self.assertEqual(len(report.table.get_children()), 19)
            report.chart_on.set(True)
            report.chart()
            self.root.update()
            self.assertTrue(report.canvas.find_all())
            report.room.set("CoinPoker")
            report.run()
            wait_report()
            self.assertEqual(report.result["hands"], 320)
        finally:
            report.win.destroy()

    def test_demo_uses_hands_from_both_rooms_and_replays_flagged_actions(self):
        self.assertTrue(self.app.is_demo)
        self.assertFalse(self.personal.exists())
        self.assertEqual(self.app.mistake_index.played, {"CoinPoker": 319, "iPoker": 324})
        self.assertEqual(profile(self.app.db), {"CoinPoker": ["HeroDemo"], "iPoker": ["HeroDemo"]})
        flags = self.app.mistake_index.flags
        self.assertEqual(len(flags), len({(f.item.hand, f.item.ref) for f in flags}))
        self.assertEqual([f.bb for f in flags], sorted((f.bb for f in flags), reverse=True))
        self.assertTrue(any(f.item.node == "distilled-sol-a2" for f in flags))
        self.assertTrue(any(f.item.node == "flop_raise_call_no_draw" for f in flags))
        self.assertEqual(self.app.scope.get(), "All hands")
        self.assertEqual(self.app.home.current[1], 643)
        self.assertEqual(len(self.app.home.current[0]), 11)
        self.assertIn("1 Splash pot excluded", self.app.status.get())

    def test_error_list_has_a_bounded_height_and_keeps_every_file(self):
        self.assertIn(__version__, self.root.title())
        failures = [f"File {i} could not be read" for i in range(400)]
        self.app.show_import_errors(failures)
        dialog = next(
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        )
        self.assertIn("400 failed files", dialog.title())
        box = next(w for w in child_widgets(dialog) if isinstance(w, ScrolledText))
        self.assertLessEqual(int(box.cget("height")), 15)
        self.assertEqual(box.get("1.0", "end-1c").splitlines(), failures)

    def test_startup_failure_shows_message_and_writes_local_traceback(self):
        directory = Path(self.tmp.name)
        startup_root = tk.Tk()
        visible_states = []

        def observe_dialog(*_args, parent):
            parent.update_idletasks()
            visible_states.append((parent.state(), parent.winfo_ismapped()))

        with (
            patch.dict("os.environ", LOCALAPPDATA=str(directory)),
            patch("sys.argv", ["Leak Finder", "--library", str(directory)]),
            patch("leakfinder.ui.tk.Tk", return_value=startup_root),
            patch(
                "leakfinder.ui.messagebox.showerror", side_effect=observe_dialog
            ) as dialog,
            self.assertRaises(SystemExit) as exited,
        ):
            main()
        self.assertEqual(exited.exception.code, 1)
        self.assertEqual(visible_states, [("withdrawn", 0)])
        with self.assertRaises(tk.TclError):
            startup_root.winfo_exists()
        log = directory / "PLO Hero Leak Finder" / "errors.log"
        self.assertIn(str(log), dialog.call_args.args[1])
        self.assertIn("OperationalError", log.read_text(encoding="utf-8"))

    def test_startup_checks_the_model_before_opening_the_library(self):
        with (
            patch("leakfinder.ui.load_model", side_effect=RuntimeError("Extract the complete Windows ZIP")),
            patch("leakfinder.ui.open_library") as opened,
        ):
            with self.assertRaisesRegex(RuntimeError, "Extract the complete Windows ZIP"):
                prepare_startup(self.root, self.personal)
            opened.assert_not_called()

    def test_startup_window_is_visible_and_responsive_during_library_open(self):
        started = Event()
        release = Event()
        worker = []
        visible = []
        ui_thread = get_ident()

        def slow_open(path):
            worker.append(get_ident())
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("Startup window did not respond")
            return open_library(path)

        def inspect_startup():
            window = next(
                (w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)),
                None,
            )
            if not started.is_set() or window is None or not window.winfo_ismapped():
                self.root.after(10, inspect_startup)
                return
            for widget in child_widgets(window):
                if isinstance(widget, ttk.Label):
                    visible.append(widget.cget("text"))
                elif isinstance(widget, ttk.Progressbar):
                    visible.append(str(widget.cget("mode")))
            release.set()

        self.root.after(10, inspect_startup)
        with patch("leakfinder.ui.open_library", side_effect=slow_open):
            self.assertTrue(prepare_startup(self.root, self.personal))
        self.assertIn("Starting PLO Hero Leak Finder…", visible)
        self.assertIn("indeterminate", visible)
        self.assertEqual(len(worker), 1)
        self.assertNotEqual(worker[0], ui_thread)

    def test_first_run_shows_about_once_and_about_remains_in_the_menu(self):
        directory = Path(self.tmp.name) / "appdata"
        with patch("leakfinder.ui.messagebox.showinfo", return_value="ok") as dialog:
            first_run_notice(self.root, directory)
            first_run_notice(self.root, directory)
            dialog.assert_called_once_with("About PLO Hero Leak Finder", ABOUT_TEXT, parent=self.root)
            self.assertEqual((directory / "about-acknowledged.txt").read_text(encoding="utf-8"), "1\n")
            self.app.help_menu.invoke("About")
            self.assertEqual(dialog.call_count, 2)
            self.assertEqual(dialog.call_args.args[1], ABOUT_TEXT)

    def test_existing_cached_judge_cards_are_refreshed_without_reindexing(self):
        from dataclasses import replace
        from leakfinder.mistakes import _save, load_index
        from leakfinder.review_queue import guide_revision

        index = self.app.mistake_index
        flag = next(f for f in index.flags if f.item.judge_rows)
        legacy = replace(flag, item=replace(flag.item, explanation="old notice", judge_rows=(
            *flag.item.judge_rows, ("", ("Model-based assessment, not a solver verdict.",)),
            ("", ("Test set: Sol confirmed old result.",)),
        )))
        revision = guide_revision(self.app.index_key)
        _save(self.app.db, revision, replace(index, flags=(legacy,)))
        with patch("leakfinder.mistakes.update_guides", side_effect=AssertionError("Reindexed")):
            current = load_index(self.app.db, revision)
        self.assertEqual(current.flags, (flag,))
        with patch("leakfinder.mistakes.hero_decisions", side_effect=AssertionError("Replayed")):
            self.assertEqual(load_index(self.app.db, revision).flags, (flag,))

    def test_street_room_and_time_filters_reuse_the_index(self):
        app = self.app
        self.assertIn("Mistakes", app.home.summary.get())
        values = app.scope_box.cget("values")
        self.assertEqual(values[:3], ("Last session", "Previous session", "Last 5 sessions"))
        self.assertEqual(values[-1], "All hands")
        self.assertIn("January 2026", values)
        january = app.db.execute("""SELECT count(*) FROM hands WHERE day LIKE '2026-01-%'
            AND id NOT IN (SELECT hand FROM splash_hands)""").fetchone()[0]
        index = app.mistake_index
        with patch("leakfinder.ui.load_index", side_effect=AssertionError("Index rebuilt")):
            app.scope.set("January 2026")
            app.paint_review()
            self.assertEqual(app.home.current[1], january)
            counts = []
            for scope in ("Last session", "Previous session", "Last 5 sessions"):
                app.scope.set(scope)
                app.paint_review()
                counts.append(app.home.current[1])
            self.assertTrue(0 < counts[0] < counts[2])
            self.assertTrue(0 < counts[1] < counts[2])
            app.room.set("iPoker")
            app.street.set("Flop")
            app.scope.set("All hands")
            app.change_room()
            self.assertIs(app.mistake_index, index)
            flags, hands, _ = app.home.current
            self.assertEqual(hands, 324)
            self.assertTrue(flags)
            self.assertTrue(all(f.item.room == "iPoker" and f.item.street == "Flop" for f in flags))

    def test_mistakes_cards_open_exact_replays_and_hide_notes_until_reveal(self):
        app = self.app
        app.scope.set("All hands")
        app.paint_review()
        flags = app.home.current[0]
        opened = []
        with patch.object(app.home, "open_hand", side_effect=lambda item: opened.append(app.open_item(item))):
            for i, flag in enumerate(flags):
                if i and i % REVIEW_PAGE_SIZE == 0:
                    app.home.following.invoke()
                card = app.home.rows.winfo_children()[i % REVIEW_PAGE_SIZE]
                button = next(w for w in child_widgets(card) if isinstance(w, ttk.Button)
                              and "Open table" in w.cget("text"))
                button.invoke()
                dialog = opened.pop()
                try:
                    item = flag.item
                    self.assertEqual((dialog.snapshot.number, dialog.snapshot.ref), (item.number, item.ref))
                    before = dialog.timeline.get("1.0", "end-1c")
                    self.assertNotIn("Played:", before)
                    self.assertNotIn(item.title, before)
                    dialog.reveal.invoke()
                    after = dialog.timeline.get("1.0", "end")
                    self.assertIn("Played: " + item.action, after)
                    self.assertIn(item.title, after)
                    self.assertIn("HAND OUTCOME", after)
                    dialog.reveal.invoke()
                    self.assertEqual(dialog.timeline.get("1.0", "end-1c"), before)
                finally:
                    dialog.close()
        self.assertEqual(self.errors, [])

    def test_recurring_leak_opens_biggest_example_first(self):
        from dataclasses import replace

        home = self.app.home
        flag = self.app.mistake_index.flags[0]
        fixtures = tuple(
            replace(flag, item=replace(flag.item, hand=i), session=str(i % 3), bb=16 - i)
            for i in range(13)
        )
        home.paint(fixtures, 100, "")
        home.recurring_button.invoke()
        self.assertEqual(len(home.rows.winfo_children()), 1)
        group, = home.rows.winfo_children()
        labels = [w for w in group.winfo_children() if isinstance(w, tk.Label)]
        self.assertIn("13 mistakes", [w.cget("text") for w in labels])
        self.assertTrue(all(w.cget("anchor") == "w" for w in labels))
        next(w for w in group.winfo_children() if isinstance(w, ttk.Button)).invoke()
        self.assertEqual(len(home.rows.winfo_children()), 12)
        with patch.object(home, "open_hand") as opened:
            first = home.rows.winfo_children()[0]
            next(w for w in child_widgets(first) if isinstance(w, ttk.Button)).invoke()
            opened.assert_called_once_with(fixtures[0].item)
        self.assertTrue(home.previous.instate(["disabled"]))
        home.following.invoke()
        self.assertEqual(len(home.rows.winfo_children()), 1)
        self.assertIn("Page 2 of 2", home.page_text.get())

    def test_menu_import_switches_to_personal_then_preserves_profile(self):
        raw = Path(__file__).parent / "fixtures" / "coin-30.hh"
        with (
            patch(
                "leakfinder.ui.filedialog.askopenfilenames", return_value=(str(raw),)
            ),
            patch("leakfinder.ui.messagebox.showinfo"),
            patch.object(
                self.app,
                "choose_hero",
                side_effect=lambda: set_profile(self.app.db, {"CoinPoker": ["Hero"]}),
            ),
        ):
            self.app.import_menu.invoke("Import files…")
            self.wait()
        self.assertFalse(self.app.is_demo)
        self.assertTrue(self.app.path.samefile(self.personal))
        self.assertEqual(
            self.app.db.execute("SELECT count(*) FROM hands").fetchone()[0], 1
        )
        self.assertEqual(profile(self.app.db)["CoinPoker"], ["Hero"])
        self.app.switch_library(True)
        self.wait()
        self.assertEqual(self.app.scope.get(), "All hands")
        self.assertEqual(
            self.app.db.execute("SELECT count(*) FROM hands").fetchone()[0], 644
        )
        self.app.switch_library(False)
        self.wait()
        self.assertEqual(self.app.scope.get(), "Last 5 sessions")
        self.assertEqual(profile(self.app.db)["CoinPoker"], ["Hero"])
        self.assertTrue(demo_path(self.personal).is_file())
        self.assertIn("My hands", self.app.library_text.get())

    def test_cancel_import_leaves_demo_active(self):
        with patch("leakfinder.ui.filedialog.askopenfilenames", return_value=()):
            self.app.import_menu.invoke("Import files…")
        self.assertTrue(self.app.is_demo)
        self.assertFalse(self.personal.exists())

    def test_folder_menu_imports_histories_from_nested_archive(self):
        archive = Path(self.tmp.name) / "archive"
        day = archive / "2025" / "03" / "22"
        day.mkdir(parents=True)
        (day / "session.XML").write_bytes(
            ET.tostring(repaired_session(original("ip-601.hh")))
        )
        (day / "ignored.jpg").write_text("not a hand history", encoding="ascii")
        with (
            patch("leakfinder.ui.filedialog.askdirectory", return_value=str(archive)),
            patch("leakfinder.ui.messagebox.showinfo") as no_files,
            patch("leakfinder.ui.messagebox.showwarning") as warning,
            patch.object(
                self.app,
                "choose_hero",
                side_effect=lambda: set_profile(
                    self.app.db, {"iPoker": ["BigNeonMax"]}
                ),
            ),
        ):
            self.app.import_menu.invoke("Import folder…")
            self.wait()
        no_files.assert_not_called()
        warning.assert_not_called()
        self.assertFalse(self.app.is_demo)
        self.assertEqual(
            self.app.db.execute(
                "SELECT room,count(*) FROM hands GROUP BY room"
            ).fetchall()[0][:],
            ("iPoker", 1),
        )
        self.assertIn("1 new hands", self.app.notice.get())
        imported = Path(self.app.db.execute("SELECT path FROM imports").fetchone()[0])
        self.assertTrue(imported.samefile(day / "session.XML"))

    def test_only_the_five_reports_are_reachable_in_both_libraries(self):
        app = self.app
        names = tuple(name for name, _ in REPORTS)
        menu = app.reports_menu
        self.assertEqual(tuple(app.nav_items), names)
        self.assertEqual(tuple(menu.entrycget(i, "label") for i in range(5)), names)
        self.assertEqual(menu.index("end"), 4)
        controls = [w.cget("text") for w in app.home.controls.winfo_children()]
        self.assertEqual(controls, ["Mistakes", "Recurring leaks"])
        with patch.object(app, "choose_hero"):
            app.switch_library(False)
            self.wait()
            set_profile(app.db, {"CoinPoker": ["Hero"]})
            app.import_paths([Path(__file__).parent / "fixtures" / "coin-30.hh"])
            self.wait()
        for demo in (False, True):
            with self.subTest(demo=demo):
                app.switch_library(demo)
                self.wait()
                for index, (name, key) in enumerate(REPORTS):
                    opened = []
                    orig = app.explore

                    def capture(dimension):
                        opened.append(orig(dimension))

                    # Check the sidebar and the Reports menu separately.
                    with patch.object(app, "explore", side_effect=capture):
                        for launch in (lambda: menu.invoke(index),
                                       lambda: app.nav_items[name][0].invoke()):
                            launch()
                            report = opened.pop()
                            if report is None:
                                self.wait()
                                self.assertEqual(app.view, key)
                                if key == "month":
                                    self.assertTrue(app.month_table.get_children())
                                elif key == "population":
                                    self.assertIn("No clear differences", app.population_text.get())
                                continue
                            try:
                                self.wait_report(report)
                                if key == "Luck":
                                    self.assertTrue(report.result)
                                else:
                                    self.assertEqual(report.rows, [])
                            finally:
                                report.win.destroy()
                for removed in ("Study", "Position", "Street", "Opponent", "Month", "Session"):
                    self.assertIsNone(app.explore(removed))

    def wait_report(self, report):
        end = time.monotonic() + 20
        while report.busy and time.monotonic() < end:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(report.busy, report.status.get())
        self.assertNotIn("Could not load", report.status.get())
        self.assertEqual(self.errors, [])

    def test_import_files_menu_shows_only_additions_from_updated_zip(self):
        self.app.switch_library(False)
        self.wait()
        set_profile(self.app.db, {"CoinPoker": ["Hero"], "iPoker": ["BigNeonMax"]})
        packed = Path(self.tmp.name) / "sessions.zip"
        with ZipFile(packed, "w", ZIP_DEFLATED) as archive:
            archive.writestr("CoinPoker/03/22/session.txt", original("coin-30.hh"))
        with patch("leakfinder.ui.filedialog.askopenfilenames", return_value=(packed,)):
            self.app.import_menu.invoke("Import files…")
            self.wait()
            self.assertEqual(self.app.mistake_index.played, {"CoinPoker": 1})
            with ZipFile(packed, "a", ZIP_DEFLATED) as archive:
                archive.writestr(
                    "iPoker/03/23/session.xml",
                    ET.tostring(repaired_session(original("ip-601.hh"))),
                )
            self.app.import_menu.invoke("Import files…")
            self.wait()
        self.assertEqual(self.app.scope.get(), "Last 5 sessions")
        self.assertEqual(self.app.mistake_index.played, {"CoinPoker": 1, "iPoker": 1})
        self.assertEqual(self.app.home.current[1], 2)
        self.assertIn("1 known hands skipped", self.app.notice.get())
        self.assertEqual(
            self.app.db.execute("SELECT count(*) FROM origins").fetchone()[0], 2
        )

    def test_duplicate_import_leaves_selected_filters_and_index_intact(self):
        app = self.app
        app.switch_library(False)
        self.wait()
        set_profile(app.db, {"CoinPoker": ["Hero"]})
        coin = Path(__file__).parent / "fixtures" / "coin-30.hh"
        app.import_paths([coin])
        self.wait()
        app.show_view("month")
        app.street.set("Flop")
        app.scope.set("All hands")
        prior = app.mistake_index
        with patch.object(app, "refresh", side_effect=AssertionError("Unnecessary refresh")):
            app.import_paths([coin])
            self.wait()
        self.assertIn("No new hands", app.notice.get())
        self.assertIs(app.mistake_index, prior)
        self.assertEqual(app.street.get(), "Flop")
        self.assertEqual(app.scope.get(), "All hands")
        self.assertEqual(app.view, "home")

    def test_first_import_confirms_detected_alias_then_shows_review_cards(self):
        coin = Path(__file__).parent / "fixtures" / "coin-30.hh"
        self.app.import_paths([coin])
        self.wait()
        dialog = next(
            w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel)
        )
        entry = next(w for w in child_widgets(dialog) if isinstance(w, tk.Text))
        self.assertEqual(entry.get("1.0", "end-1c"), "Hero")
        self.assertFalse(profile(self.app.db)["CoinPoker"])
        save = next(w for w in child_widgets(dialog) if isinstance(w, ttk.Button))
        save.invoke()
        self.wait()
        self.assertEqual(profile(self.app.db)["CoinPoker"], ["Hero"])
        self.assertEqual(self.app.view, "home")
        self.assertEqual(self.app.home.current[1], 1)
        self.assertFalse(self.app.home.current[0])
        self.assertFalse(any(isinstance(w, ttk.Button) for w in child_widgets(self.app.home.rows)))

    def test_top_leaks_opens_a_real_hand_from_a_confirmed_spot(self):
        from types import SimpleNamespace
        from leakfinder.line_ranking import report as calculate

        with closing(connect(self.app.path)) as db:
            estimates, _ = calculate(db, confirmation_only=True)
        spot = next(e for e in estimates if e.cells)
        confirmed = SimpleNamespace(line=spot.line, raw=-1.5, hero_hands=spot.hero_hands,
                                    cells=spot.cells, status="Confirmed")
        with patch("leakfinder.line_ui.report", return_value=([confirmed], (0, 0))):
            report = self.app.explore("Lines")
            self.wait_report(report)
        try:
            self.assertEqual(len(report.tree.get_children()), 1)
            report.tree.selection_set("0")
            hands = report.open_spot()
            self.assertTrue(hands.rows)
            hands.tree.selection_set("0")
            _, _, number, hero, ref = hands.rows[0]
            dialog = hands.replay()
            try:
                self.assertEqual((dialog.snapshot.number, dialog.snapshot.hero, dialog.snapshot.ref),
                                 (number, hero, ref))
            finally:
                dialog.close()
        finally:
            report.win.destroy()
