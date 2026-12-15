import tkinter as tk
import unittest
from datetime import date
from tkinter import ttk

from leakfinder.date_fields import date_field, report_day
from leakfinder.review_queue import validate_review_day


class DateFieldsTests(unittest.TestCase):
    def test_manual_dates(self):
        for text in ("15.12.2026", "15.12.2026.", "2026-12-15"):
            self.assertEqual(report_day(text), "2026-12-15")
            self.assertEqual(validate_review_day(text), "2026-12-15")
        self.assertEqual(report_day(""), "")
        self.assertEqual(report_day("29.2.2024"), "2024-02-29")
        for text in ("29.02.2026", "31.04.2026", "2026-13-01"):
            with self.assertRaisesRegex(ValueError, "DD.MM.YYYY"):
                report_day(text)

    def test_pick_date_and_clear(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        value = tk.StringVar(root, "2023-12-15")
        date_field(root, "From", value, lambda: None)

        def click(container, text):
            next(w for w in container.winfo_children()
                 if isinstance(w, ttk.Button) and w.winfo_manager()
                 and w.cget("text") == text).invoke()

        def open_calendar():
            button = next(w for w in root.winfo_children() if isinstance(w, ttk.Button))
            self.assertFalse(button.cget("text"))
            self.assertTrue(button.cget("image"))
            button.invoke()
            root.update()
            entry = next(w for w in root.winfo_children() if isinstance(w, ttk.Entry))
            window = next(w for w in entry.winfo_children() if isinstance(w, tk.Toplevel))
            return window.winfo_children()[0]

        body = open_calendar()
        click(body, ">")
        click(body, ">")
        click(body, "29")
        self.assertEqual(value.get(), "29.02.2024")
        click(open_calendar(), "Clear")
        self.assertEqual(value.get(), "")
        click(open_calendar(), "Today")
        self.assertEqual(report_day(value.get()), date.today().isoformat())
