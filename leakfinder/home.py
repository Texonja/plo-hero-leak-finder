"""The post-session hand review list."""

import tkinter as tk
from tkinter import ttk

from .distill_explanation import judge_spans
from .mistakes import recurring
from .review_queue import REVIEW_PAGE_SIZE

BG = "#edf2f6"
INK = "#192f43"
MUTED = "#516577"
NAV = "#dbe5ed"
NAV_ACTIVE = "#c7d7e4"
ORANGE = "#ff7900"
PLAYED_RED = "#a51c30"
SUGGESTED_GREEN = "#18603a"
LINE = "#cbd7e0"
WHITE = "#ffffff"
SUITS = {
    "s": ("♠", "#24364b"),
    "h": ("♥", "#ad3b46"),
    "d": ("♦", "#3066a2"),
    "c": ("♣", "#23715c"),
}


class HandReview(ttk.Frame):
    def __init__(self, parent, open_hand):
        super().__init__(parent)
        self.open_hand = open_hand
        self.current = None
        self.show_recurring = False
        self.group = None
        self.page = 0
        self.controls = ttk.Frame(self)
        self.controls.pack(fill="x", pady=(0, 4))
        self.mistakes_button = ttk.Button(
            self.controls, text="Mistakes", command=lambda: self._mode(False)
        )
        self.mistakes_button.pack(side="left")
        self.recurring_button = ttk.Button(
            self.controls, text="Recurring leaks", command=lambda: self._mode(True)
        )
        self.recurring_button.pack(side="left", padx=(8, 0))
        pager = ttk.Frame(self)
        pager.pack(side="bottom", fill="x", pady=(5, 2))
        self.summary = tk.StringVar(value="Finding Hero decisions…")
        summary_label = ttk.Label(
            pager,
            textvariable=self.summary,
            foreground=INK,
            font=("Segoe UI", 10, "bold"),
            wraplength=500,
        )
        summary_label.pack(side="left")
        pager.bind(
            "<Configure>",
            lambda event: summary_label.configure(
                wraplength=min(500, max(180, event.width - 290))
            ),
        )
        ttk.Style(self).configure(
            "ReviewPage.TButton", font=("Segoe UI", 11, "bold"), padding=(9, 4)
        )
        self.previous = ttk.Button(
            pager,
            text="◀ Previous",
            style="ReviewPage.TButton",
            command=lambda: self._move(-1),
        )
        self.following = ttk.Button(
            pager,
            text="Next ▶",
            style="ReviewPage.TButton",
            command=lambda: self._move(1),
        )
        self.page_text = tk.StringVar()
        self.page_number = ttk.Label(pager, textvariable=self.page_text)
        panel = ttk.Frame(self)
        panel.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(panel, bg=BG, highlightthickness=0, yscrollincrement=14)
        self.scroll = ttk.Scrollbar(panel, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scroll.pack(side="right", fill="y")
        self.rows = tk.Frame(self.canvas, bg=BG)
        self.frame_id = self.canvas.create_window(0, 0, anchor="nw", window=self.rows)
        self.rows.bind(
            "<Configure>",
            lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind("<Configure>", self._resize)
        self.bind("<Map>", lambda _: self.canvas.yview_moveto(0))
        self.wrapping = []
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.rows.bind("<MouseWheel>", self._wheel)

    def _resize(self, event):
        self.canvas.itemconfigure(self.frame_id, width=event.width)
        for label in self.wrapping:
            label.configure(wraplength=max(240, event.width - 205))

    def _wheel(self, event):
        if self.canvas.yview() != (0.0, 1.0):
            self.canvas.yview_scroll(
                -int(event.delta / 120) or (-1 if event.delta > 0 else 1), "units"
            )
        return "break"

    def clear(self, message):
        self.current = None
        self.mistakes_button.state(["disabled"])
        self.recurring_button.state(["disabled"])
        self._hide_pager()
        self._clear_cards(message)

    def _clear_cards(self, message):
        for child in self.rows.winfo_children():
            child.destroy()
        self.wrapping.clear()
        self.summary.set(message)
        self.canvas.yview_moveto(0)

    def paint(self, flags, hands, empty):
        self.current = flags, hands, empty
        self.groups = recurring(flags)
        self.group = None
        self.page = 0
        self._render()

    def _mode(self, show_recurring):
        self.show_recurring = show_recurring
        self.group = None
        self.page = 0
        self._render()

    def _open_group(self, group):
        self.group = group
        self.page = 0
        self._render()

    def _move(self, delta):
        self.page += delta
        self._render()

    def _hide_pager(self):
        for widget in (self.previous, self.following, self.page_number):
            widget.pack_forget()

    def _render(self):
        if self.current is None:
            return
        flags, hands, empty = self.current
        self._hide_pager()
        self.mistakes_button.state(["disabled" if not self.show_recurring else "!disabled"])
        self.recurring_button.state(["disabled" if self.show_recurring and self.group is None else "!disabled"])
        if self.group:
            selected, name = self.group.flags, self.group.name
        elif self.show_recurring:
            selected, name = self.groups, "Recurring leaks"
        else:
            selected, name = flags, "Mistakes"
        self._clear_cards(f"{name} ({len(selected):,})   ·   {hands:,} hands played")
        if not selected:
            message = (
                "No mistake repeated at least 10 times across 3 sessions."
                if self.show_recurring and flags else empty
            )
            ttk.Label(self.rows, text=message, wraplength=650).pack(anchor="w", padx=12, pady=12)
            return
        pages = (len(selected) + REVIEW_PAGE_SIZE - 1) // REVIEW_PAGE_SIZE
        self.page = min(max(0, self.page), pages - 1)
        if pages > 1:
            self.page_text.set(f"Page {self.page + 1:,} of {pages:,}")
            self.previous.pack(side="left", padx=(12, 4))
            self.page_number.pack(side="left", padx=5)
            self.following.pack(side="left", padx=(4, 0))
            self.previous.configure(state="normal" if self.page else "disabled")
            self.following.configure(state="normal" if self.page + 1 < pages else "disabled")
        start = self.page * REVIEW_PAGE_SIZE
        for entry in selected[start:start + REVIEW_PAGE_SIZE]:
            if self.show_recurring and not self.group:
                self._group_card(entry)
            else:
                self._card(entry)

    def _group_card(self, group):
        frame = self._card_frame()
        name = tk.Label(
            frame, text=group.name, bg=WHITE, fg=INK, anchor="w", justify="left",
            font=("Segoe UI", 13, "bold"),
        )
        name.grid(row=0, column=0, sticky="ew")
        name.configure(wraplength=max(240, self.canvas.winfo_width() - 205))
        self.wrapping.append(name)
        tk.Label(
            frame, text=f"{len(group.flags):,} mistakes", bg=WHITE, fg=MUTED, anchor="w",
            font=("Segoe UI", 10),
        ).grid(row=1, column=0, sticky="w", pady=(3, 0))

        def open_group():
            self._open_group(group)

        button = ttk.Button(
            frame, text="Open examples  ›", style="Review.TButton", command=open_group,
        )
        button.grid(row=0, column=1, rowspan=2, sticky="e", padx=(12, 0))
        self._wire_card(frame, button, open_group)

    def _card_frame(self):
        frame = tk.Frame(
            self.rows,
            bg=WHITE,
            highlightbackground=LINE,
            highlightthickness=1,
            padx=15,
            pady=12,
            cursor="hand2",
        )
        frame.pack(fill="x", pady=(0, 7), padx=(0, 6))
        frame.columnconfigure(0, weight=1)
        return frame

    def _card(self, flag):
        item = flag.item
        cards, pos = item.cards, item.position
        frame = self._card_frame()
        meta = tk.Frame(frame, bg=WHITE)
        meta.grid(row=0, column=0, sticky="w")
        tk.Label(
            meta,
            text=item.street.upper(),
            bg="#e4edf4",
            fg="#334f68",
            padx=6,
            pady=1,
            font=("Segoe UI", 8, "bold"),
        ).pack(side="left")
        identity = "  ·  ".join(
            s for s in (item.room, "#" + str(item.number), pos, f"{flag.bb:,.1f} BB in play") if s
        )
        tk.Label(meta, text=identity, bg=WHITE, fg=MUTED, font=("Segoe UI", 9)).pack(
            side="left", padx=7
        )
        title = tk.Label(
            frame,
            text=item.title if item.suggested else "Likely mistake",
            bg=WHITE,
            fg=INK,
            justify="left",
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        )
        title.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        row = 2
        if item.played and item.suggested:
            comparison = tk.Frame(frame, bg=WHITE)
            comparison.grid(row=row, column=0, sticky="w", pady=(3, 0))
            for text, color in (
                ("Played", INK),
                (item.played, PLAYED_RED if item.difference else INK),
                ("  ·  Alternative", INK),
                (item.suggested, SUGGESTED_GREEN),
            ):
                tk.Label(
                    comparison,
                    text=text,
                    bg=WHITE,
                    fg=color,
                    font=("Segoe UI", 10, "normal" if color == INK else "bold"),
                ).pack(side="left")
            row += 1
        labels = [title]
        if item.judge_rows:
            rows = tuple(
                (heading, tuple(part for part in parts if part != "0 nut outs"))
                if heading == "Hand" else (heading, parts)
                for heading, parts in item.judge_rows
            )
            body = tk.Text(frame, width=1, height=len(item.judge_rows), wrap="word", bg=WHITE,
                           fg=INK, relief="flat", borderwidth=0, highlightthickness=0,
                           padx=0, pady=0, spacing3=3, font=("Segoe UI", 10), takefocus=False)
            body.tag_configure("judge_bold", font=("Segoe UI", 10, "bold"))
            for text, bold in judge_spans(rows):
                body.insert("end", text, "judge_bold" if bold else ())
            body.configure(state="disabled")
            body.grid(row=row, column=0, sticky="ew", pady=(5, 0))

            def fit_judge_body(_event):
                if body.winfo_width() > 1:
                    wrapped = body.count("1.0", "end-1c", "update", "displaylines")
                    if isinstance(wrapped, tuple):
                        wrapped = wrapped[0]
                    height = max(len(item.judge_rows), 1 + (wrapped or 0))
                    if int(body.cget("height")) != height:
                        body.configure(height=height)

            body.bind("<Configure>", fit_judge_body)
        else:
            reason = tk.Label(
                frame, text=item.explanation or item.reason, bg=WHITE, fg=INK,
                justify="left", font=("Segoe UI", 10), anchor="w",
            )
            reason.grid(row=row, column=0, sticky="ew", pady=(2, 0))
            labels.append(reason)
        for label in labels:
            label.configure(wraplength=max(240, self.canvas.winfo_width() - 205))
            self.wrapping.append(label)
        right = tk.Frame(frame, bg=WHITE)
        right.grid(row=0, column=1, rowspan=row + 2, sticky="ne", padx=(12, 0))
        pocket = tk.Frame(right, bg=WHITE)
        pocket.pack(anchor="e")
        if len(cards) == 4:
            for card in cards:
                suit, color = SUITS[card[-1].lower()]
                tk.Label(
                    pocket,
                    text=card[:-1] + suit,
                    fg=color,
                    bg="#f7f9fb",
                    width=3,
                    highlightthickness=1,
                    highlightbackground=LINE,
                    font=("Segoe UI", 11, "bold"),
                    pady=3,
                ).pack(side="left", padx=(2, 0))
        button = ttk.Button(
            right,
            text="Open table  ›",
            style="Review.TButton",
            command=lambda: self.open_hand(item),
        )
        button.pack(anchor="e", pady=(9 if cards else 0, 0))

        self._wire_card(frame, button, lambda: self.open_hand(item))

    def _wire_card(self, frame, button, open_card):
        def wire(widget):
            widget.bind("<MouseWheel>", self._wheel)
            if widget is not button:
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _: open_card())
            for child in widget.winfo_children():
                wire(child)

        wire(frame)

        def reveal(_):
            top, bottom = frame.winfo_y(), frame.winfo_y() + frame.winfo_height()
            visible = self.canvas.canvasy(0)
            extent = max(1, self.rows.winfo_height())
            if top < visible:
                self.canvas.yview_moveto(top / extent)
            elif bottom > visible + self.canvas.winfo_height():
                self.canvas.yview_moveto((bottom - self.canvas.winfo_height()) / extent)

        button.bind("<FocusIn>", reveal)
