"""Offline cash report for deals and single-board runouts."""

import threading
import tkinter as tk
from contextlib import closing
from queue import Empty, Queue
from tkinter import ttk

from . import luck
from .date_fields import date_field
from .home import INK, MUTED
from .replay_view import available_actions, chip_text
from .storage import connect, profile
from .table_ui import open_table

COLUMNS = (
    ("name", "Event", 316),
    ("n", "Chances", 80),
    ("observed", "Actual", 128),
    ("expected", "Expected", 128),
    ("difference", "Difference", 128),
    ("status", "Result", 136),
)
DRAW_LABELS = {
    "Flush draw → flush+": "Hit a flush draw",
    "Straight draw → straight+": "Hit a straight draw",
    "Set / two pair → full house+": "Set or two pair filled up",
}
STATUS_LABELS = {"Within range": "Usual variation", "No opportunities": "No chances"}
HINTS = (
    "Any repeated rank, including trips and quads.",
    "Two, three or four aces in the four-card deal.",
    "Exactly two cards in each of two suits.",
    "Four consecutive distinct ranks. An ace can be high or low.",
    "All four hole cards have the same suit.",
    "Exactly one pocket pair. The flop contains one or both remaining cards of its rank.",
    "Two distinct pocket pairs. The flop hits at least one of their ranks.",
    "At least two hole cards of one suit. The flop gives a direct flush draw, a flush or a stronger made hand.",
    "PLO4 straight, flush, full house, quads or straight flush on the flop.",
    "Four different hole ranks. The best legal flop hand is at least two pair.",
    "One card can make a flush. Count all unseen cards making a flush or better.",
    "One card can complete a straight. Count all unseen cards making a straight or better.",
    "Starting from a set or two pair, count cards making a full house, quads or a straight flush.",
)


def row_status(row):
    return "Check parser" if row["check_parser"] else row["status"]


def display_row(name, row):
    street, event = name.split(" · ", 1)
    if street == "Combined":
        street = "Turn + river"
    label = f"{street} · {DRAW_LABELS.get(event, event)}"
    n = row["n"]
    status = row_status(row)
    status = STATUS_LABELS.get(status, status)
    if not n:
        return label, "0", "—", "—", "—", status
    actual = row["observed"]
    expected = row["expected"]
    diff = row["difference"]
    direction = "fewer" if diff < 0 else "more"
    return (
        label,
        f"{n:,}",
        f"{actual:,}  ({actual / n:.2%})",
        f"{expected:,.0f}  ({expected / n:.2%})",
        f"{abs(diff):,.0f} {direction}" if abs(diff) >= 0.5 else "About even",
        status,
    )


def report_summary(rows):
    results = [row_status(row) for row in rows.values()]
    counts = [
        f"{results.count(status)} {label}"
        for status, label in (
            ("Check parser", "to check in the hand history"),
            ("Unusual", "unusual"),
            ("Within range", "within the usual range"),
            ("Small sample", "with small samples"),
        )
        if status in results
    ]
    return f"Stats · {' · '.join(counts)}" if counts else "No chances in this selection"


class LuckWindow:
    def __init__(self, parent, path, room):
        from .ui import table

        self.path = path
        self.win = tk.Toplevel(parent)
        self.win.title("Luck and variance · PLO Hero Leak Finder")
        self.win.geometry(
            f"{min(1220, self.win.winfo_screenwidth() - 40)}x{min(765, self.win.winfo_screenheight() - 90)}"
        )
        self.messages = Queue()
        self.closed = threading.Event()

        def destroyed(event):
            if event.widget == self.win:
                self.closed.set()
                self.win.after_cancel(self.timer)

        self.win.bind("<Destroy>", destroyed)
        self.pending = False
        self.busy = False
        self.result = None
        body = ttk.Frame(self.win, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Luck and variance", font=("Segoe UI", 19, "bold")).pack(
            anchor="w"
        )
        ttk.Label(
            body,
            text="Compare the cards you got with the odds. Advice is independent of these results.",
        ).pack(anchor="w")
        controls = ttk.Frame(body)
        controls.pack(fill="x", pady=7)

        def combo(label, values, initial, width):
            ttk.Label(controls, text=label).pack(side="left")
            var = tk.StringVar(self.win, value=initial)
            widget = ttk.Combobox(
                controls, state="readonly", textvariable=var, values=values, width=width
            )
            widget.pack(side="left", padx=(3, 9))
            return var, widget

        self.room, _ = combo("Room", ("Both", "CoinPoker", "iPoker"), room, 10)
        self.alias, self.alias_box = combo(
            "Hero", ("All selected",), "All selected", 15
        )
        self.stake, self.stake_box = combo(
            "Big blind", ("All stakes",), "All stakes", 12
        )
        self.start, self.end = tk.StringVar(self.win), tk.StringVar(self.win)
        dates = ttk.Frame(body)
        dates.pack(fill="x", pady=(0, 7))
        for label, var in (("From", self.start), ("Through", self.end)):
            date_field(dates, label, var, self.run)
        self.apply = ttk.Button(dates, text="Apply filters", command=self.run)
        self.apply.pack(side="left", padx=6)
        ttk.Label(dates, text="DD.MM.YYYY or YYYY-MM-DD, inclusive").pack(side="left")
        options = ttk.Frame(body)
        options.pack(fill="x")
        self.all_flops = tk.BooleanVar(self.win)
        ttk.Checkbutton(
            options,
            variable=self.all_flops,
            text="Include flops dealt after a preflop fold",
            command=self.run,
        ).pack(side="left")
        self.chart_on = tk.BooleanVar(self.win)
        ttk.Checkbutton(
            options,
            variable=self.chart_on,
            text="Show difference chart",
            command=self.chart,
        ).pack(side="left", padx=14)
        self.status = tk.StringVar(self.win)
        ttk.Label(body, textvariable=self.status, foreground=MUTED).pack(
            anchor="w", pady=3
        )
        self.summary = tk.StringVar(self.win)
        ttk.Label(body, textvariable=self.summary, font=("Segoe UI", 11, "bold")).pack(
            anchor="w", pady=(1, 6)
        )
        self.area = ttk.Frame(body)
        self.area.pack(fill="both", expand=True)
        self.chart_hint = ttk.Label(
            body,
            text="Longer bars show a bigger difference from what you'd usually see on that many chances.",
            foreground=MUTED,
        )
        self.canvas = tk.Canvas(
            self.area, width=244, background="white", highlightthickness=0
        )
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.results_grid = ttk.Frame(self.area)
        self.results_grid.pack(side="left", fill="both", expand=True)
        self.table = table(self.results_grid, COLUMNS, heights=19)
        self.table.column("name", minwidth=290, stretch=False)
        for key, _, width in COLUMNS[1:]:
            self.table.heading(key, anchor="center")
            self.table.column(key, anchor="center", minwidth=width - 8, stretch=True)
        self.table.bind("<Configure>", lambda _: self.win.after_idle(self.draw))
        previous_scroll = self.table.cget("yscrollcommand")

        def scroll(first, last):
            if previous_scroll:
                self.table.tk.call(previous_scroll, first, last)
            self.win.after_idle(self.draw)

        self.table.configure(yscrollcommand=scroll)
        self.table.tag_configure("warning", background="#ffe0bd", foreground=INK)
        self.table.bind("<<TreeviewSelect>>", lambda _: self.detail())
        self.hint = tk.StringVar(self.win)
        ttk.Label(body, textvariable=self.hint, wraplength=1080).pack(
            anchor="w", pady=4
        )
        self.samples = ttk.Frame(body)
        self.samples.pack(fill="x")
        ttk.Label(
            body,
            text="With many stats, a few can look unusual by chance. "
            "Small sample means fewer than 30 expected hits.",
            wraplength=1100,
            foreground=MUTED,
        ).pack(anchor="w")
        self.exclusions = tk.StringVar(self.win)
        ttk.Label(body, textvariable=self.exclusions, wraplength=1110).pack(
            anchor="w", pady=4
        )
        self.stakes = {}
        self.run()
        self.timer = self.win.after(80, self.poll)

    def run(self):
        if self.busy:
            self.pending = True
            return
        self.busy = True
        self.apply.state(["disabled"])
        self.status.set("Checking the local luck index…")
        self.summary.set("")
        args = (
            self.room.get(),
            self.stakes.get(self.stake.get()),
            self.start.get().strip(),
            self.end.get().strip(),
            "" if self.alias.get() == "All selected" else self.alias.get(),
            self.all_flops.get(),
        )

        def progress(n):
            if self.closed.is_set():
                raise InterruptedError()
            if n and n % 4096 == 0:
                self.messages.put(("status", f"Indexed {n:,} hands…"))

        def work():
            try:
                with closing(connect(self.path)) as db:

                    def rejection_progress(n):
                        if self.closed.is_set():
                            raise InterruptedError()
                        self.messages.put(
                            (
                                "status",
                                f"Checking exclusions from older imports · {n:,} files…",
                            )
                        )

                    luck.refresh(db, progress, rejection_progress=rejection_progress)
                    aliases = sorted(
                        {n for names in profile(db).values() for n in names}
                    )
                    stakes = {
                        f"{chip_text(bb)} {currency}": (currency, bb)
                        for bb, currency in db.execute(
                            "SELECT DISTINCT bb,currency FROM facts ORDER BY currency,bb"
                        )
                    }
                    result = luck.report(db, *args)
                self.messages.put(("report", (result, aliases, stakes, args[-1])))
            except Exception as exc:
                self.messages.put(("error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if self.closed.is_set():
            return
        try:
            while True:
                kind, data = self.messages.get_nowait()
                if kind == "status":
                    self.status.set(data)
                    continue
                self.busy = False
                self.apply.state(["!disabled"])
                if kind == "error":
                    self.status.set(f"Could not load report. {data}")
                else:
                    self.show(*data)
                if self.pending:
                    self.pending = False
                    self.run()
        except Empty:
            pass
        self.timer = self.win.after(100, self.poll)

    def show(self, result, aliases, stakes, all_flops):
        self.result = result
        self.stakes = stakes
        self.alias_box.configure(values=["All selected", *aliases])
        self.stake_box.configure(values=["All stakes", *stakes])
        self.status.set(
            f"{result['hands']:,} Hero hands · "
            + ("All dealt flops" if all_flops else "Flops seen by Hero")
            + " · Recorded turn and river cards count after a fold, too."
        )
        self.summary.set(report_summary(result["rows"]))
        self.table.delete(*self.table.get_children())
        for i, (name, r) in enumerate(result["rows"].items()):
            self.table.insert(
                "",
                "end",
                iid=str(i),
                values=display_row(name, r),
                tags=("warning",)
                if r["check_parser"] or r["status"] == "Unusual"
                else (),
            )
        self.table.selection_set("0")
        excluded = list(result["excluded"].items()) + list(
            result["import_excluded"].items()
        )
        text = "Excluded from this selection · " + (
            ", ".join(f"{k} ({v:,})" for k, v in excluded) or "0"
        )
        if result["outside_hero_selection"]:
            text += (
                f" · Outside selected Hero seats: {result['outside_hero_selection']:,}"
            )
        unknown = result["unattributed_import_records"]
        if unknown:
            text += (
                " · Import records with insufficient filter information · "
                + ", ".join(f"{k} ({v:,})" for k, v in unknown.items())
            )
        self.exclusions.set(text)
        self.detail()
        self.chart()

    def detail(self):
        selection = self.table.selection()
        if not selection or not self.result:
            return
        i = int(selection[0])
        name = luck.NAMES[i]
        row = self.result["rows"][name]
        hint = HINTS[i if i < 10 else 10 + (i - 10) % 3]
        examples = self.result["examples"].get(name, ())
        if row["check_parser"] and examples:
            hint += " Review the example hands to check that their cards were imported correctly."
        self.hint.set(hint)
        for child in self.samples.winfo_children():
            child.destroy()
        for index, (hid, _, number, hero) in enumerate(examples):
            ttk.Button(
                self.samples,
                text=f"Replay #{number}",
                command=lambda h=hid, n=hero: self.replay(h, n),
            ).grid(row=index // 5, column=index % 5)

    def replay(self, hid, hero):
        with closing(connect(self.path)) as db:
            options = available_actions(db, hid)
        action = next((o for o in options if o.name == hero), next(iter(options), None))
        open_table(
            self.win,
            self.path,
            hid,
            action.ref if action else None,
            hero=hero,
            actor=action.name if action else hero,
        )

    def chart(self):
        if self.chart_on.get():
            self.chart_hint.pack(anchor="w", before=self.area, pady=(0, 3))
            self.canvas.pack(side="right", fill="y", before=self.results_grid)
            self.draw()
        else:
            self.chart_hint.pack_forget()
            self.canvas.pack_forget()

    def draw(self):
        if self.closed.is_set() or not self.chart_on.get() or not self.result:
            return
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        rows = list(self.result["rows"].values())
        scale = max(4, max(abs(r["z"] or 0) for r in rows))

        def x(z):
            return w / 2 + z * (w / 2 - 16) / scale

        for z in (-3, 0, 3):
            c.create_line(
                x(z), 25, x(z), h - 8, fill="#a8b4be", dash=(3, 2) if z else ()
            )
        c.create_text(8, 12, text="Less often", anchor="w", fill=MUTED)
        c.create_text(x(0), 12, text="Expected", fill=INK)
        c.create_text(w - 8, 12, text="More often", anchor="e", fill=MUTED)
        for i, row in enumerate(rows):
            z = row["z"]
            box = self.table.bbox(str(i)) if self.table.exists(str(i)) else ()
            if z is not None and box:
                y = self.table.winfo_rooty() - c.winfo_rooty() + box[1] + box[3] / 2
                warn = row_status(row) in {"Check parser", "Unusual"}
                c.create_rectangle(
                    x(0),
                    y - 4,
                    x(z),
                    y + 4,
                    fill="#ed811e" if warn else "#37738a",
                    outline="",
                )
