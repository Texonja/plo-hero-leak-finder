"""Top losses against the pool, with replay links."""

import json
import tkinter as tk
from contextlib import closing
from queue import Empty, Queue
from threading import Event, Thread
from tkinter import ttk

from .line_ranking import report
from .storage import connect, data_revision, profile
from .table_ui import open_table


def top_spots(db, room, progress=None):
    key = json.dumps([data_revision(db), profile(db)], sort_keys=True)
    db.execute("""CREATE TABLE IF NOT EXISTS top_leaks_v1(
        room TEXT PRIMARY KEY, revision TEXT, rows TEXT)""")
    cached = db.execute(
        "SELECT rows FROM top_leaks_v1 WHERE room=? AND revision=?", (room, key)
    ).fetchone()
    if cached is not None:
        return json.loads(cached[0])
    ranking, _ = report(db, room, progress, confirmation_only=True)
    rows = [(e.line, -e.raw, e.hero_hands, e.cells)
            for e in ranking if e.status == "Confirmed" and e.raw < 0]
    if key == json.dumps([data_revision(db), profile(db)], sort_keys=True):
        with db:
            db.execute("INSERT OR REPLACE INTO top_leaks_v1 VALUES(?,?,?)",
                       (room, key, json.dumps(rows)))
    return rows


def title(line):
    labels = {"HU": "Heads-up", "Single-raised": "Single-raised pot",
              "3-bet": "3-bet pot", "Facing 4-bet+": "Facing a 4-bet or more"}
    return " · ".join(labels.get(word, word) for word in line)


class LineWindow:
    def __init__(self, parent, path, room):
        from .ui import table

        self.path = path
        self.win = tk.Toplevel(parent)
        self.win.title("Top leaks")
        self.win.geometry("800x520")
        self.closed = Event()
        self.messages = Queue()
        self.busy = True
        self.rows = []
        self.status = tk.StringVar(self.win, value="Checking the decision index…")
        frame = ttk.Frame(self.win, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Spots where you lose the most",
                  font=("Segoe UI", 17, "bold")).pack(anchor="w")
        ttk.Label(frame, text="Compared with the pool. The hands you bring to a spot affect your results.",
                  wraplength=720).pack(anchor="w", pady=(4, 8))
        self.tree = table(frame, [
            ("spot", "Spot", 430), ("loss", "BB lost per 100 hands", 170), ("hands", "Hands", 95)
        ])
        self.tree.bind("<Double-1>", self.open_spot)
        self.tree.bind("<Return>", self.open_spot)
        ttk.Label(frame, textvariable=self.status, wraplength=720).pack(anchor="w", pady=5)

        def progress(n):
            if self.closed.is_set():
                raise InterruptedError()
            self.messages.put(("progress", f"Checking hands for Top leaks · {n:,} checked"))

        def worker():
            try:
                with closing(connect(path)) as db:
                    self.messages.put(("ready", top_spots(db, room, progress)))
            except Exception as exc:
                self.messages.put(("error", str(exc)))

        self.win.bind("<Destroy>", self.destroyed)
        self.timer = self.win.after(70, self.poll)
        Thread(target=worker, daemon=True).start()

    def destroyed(self, event):
        if event.widget == self.win:
            self.closed.set()
            self.win.after_cancel(self.timer)

    def poll(self):
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "progress":
                    self.status.set(value)
                    continue
                self.busy = False
                if kind == "error":
                    self.status.set("Could not load Top leaks. " + value)
                    return
                self.rows = value
                for i, (line, loss, hands, _) in enumerate(value):
                    self.tree.insert("", "end", iid=str(i),
                                     values=(title(line), f"{loss:,.2f}", f"{hands:,}"))
                self.status.set("Double-click a spot to open its hands." if value else
                                "No clear losses compared with the pool yet.")
                return
        except Empty:
            self.timer = self.win.after(70, self.poll)

    def open_spot(self, _event=None):
        selected = self.tree.selection()
        if selected:
            line, _, _, cells = self.rows[int(selected[0])]
            return SpotHands(self.win, self.path, line, cells)


class SpotHands:
    def __init__(self, parent, path, line, cells):
        from .ui import table

        self.path, self.cells, self.page = path, cells, 0
        self.win = tk.Toplevel(parent)
        self.win.title(title(line))
        self.win.geometry("650x510")
        self.rows = []
        self.tree = table(self.win, [
            ("room", "Room", 125), ("number", "Hand", 170), ("ref", "Decision", 150)
        ], heights=13)
        self.tree.bind("<Double-1>", self.replay)
        self.tree.bind("<Return>", self.replay)
        bar = ttk.Frame(self.win, padding=8)
        bar.pack(fill="x")
        self.previous = ttk.Button(bar, text="Previous", command=lambda: self.move(-1))
        self.following = ttk.Button(bar, text="Next", command=lambda: self.move(1))
        self.previous.pack(side="left")
        self.following.pack(side="left", padx=5)
        ttk.Button(bar, text="Open table", command=self.replay).pack(side="right")
        self.load()

    def move(self, delta):
        self.page += delta
        self.load()

    def load(self):
        with closing(connect(self.path)) as db:
            rows = db.execute("""SELECT h.id,h.room,h.number,s.name,x.ref
                FROM spot_refs x JOIN hands h ON h.id=x.hand
                JOIN spot_hands l ON l.hand=h.id
                JOIN seats s ON s.hand=h.id
                JOIN aliases a ON a.room=h.room AND a.name=s.name
                WHERE x.cell IN (SELECT value FROM json_each(?)) AND l.selected=1 AND l.reason=''
                  AND h.conflict=0 AND (h.hint='' OR h.hint=s.name)
                ORDER BY h.id DESC,x.ref LIMIT 101 OFFSET ?""",
                (json.dumps(self.cells), self.page * 100)).fetchall()
        self.rows = rows[:100]
        self.tree.delete(*self.tree.get_children())
        for i, (_, room, number, _, ref) in enumerate(self.rows):
            self.tree.insert("", "end", iid=str(i), values=(room, number, ref))
        self.previous.configure(state="normal" if self.page else "disabled")
        self.following.configure(state="normal" if len(rows) > 100 else "disabled")

    def replay(self, _event=None):
        selected = self.tree.selection()
        if selected:
            hand, _, _, hero, ref = self.rows[int(selected[0])]
            return open_table(self.win, self.path, hand, ref, hero=hero)
