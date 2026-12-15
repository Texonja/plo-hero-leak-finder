"""Calendar picker and date input shared by the report filters."""

import calendar
import re
from datetime import date


def report_day(value):
    """Keep open bounds empty and compare dates in ISO order."""
    value = (value or "").strip()
    if not value:
        return ""
    try:
        match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\.?", value)
        if match:
            day, month, year = map(int, match.groups())
            return date(year, month, day).isoformat()
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError("Enter a valid date in DD.MM.YYYY or YYYY-MM-DD format.")


def _calendar_icon(parent):
    from tkinter import PhotoImage

    size = max(18, round(parent.winfo_fpixels("13.5p")))
    icon = PhotoImage(master=parent, width=size, height=size)

    def box(color, *bounds):
        icon.put(color, to=tuple(round(x * size / 18) for x in bounds))

    ink = "#243f54"
    box(ink, 1, 2, 17, 18)
    box("#e34b36", 2, 3, 16, 7)
    box("#ffffff", 2, 7, 16, 17)
    for x in (4, 12):
        box(ink, x, 0, x + 2, 5)
    for y in (9, 13):
        for x in (4, 8, 12):
            box("#e34b36" if (x, y) == (8, 13) else ink, x, y, x + 2, y + 2)
    return icon


def date_field(parent, label, variable, apply):
    from tkinter import ttk

    ttk.Label(parent, text=label).pack(side="left")
    entry = ttk.Entry(parent, textvariable=variable, width=12)
    entry.pack(side="left", padx=4)
    entry.bind("<Return>", lambda _: apply())
    icon = _calendar_icon(parent)
    button = ttk.Button(
        parent, image=icon, padding=3,
        command=lambda: choose_day(entry, label, variable),
    )
    button.icon = icon  # Keep the Tk image alive for the lifetime of the button.
    button.pack(side="left", padx=(0, 10))


def choose_day(entry, label, variable):
    import tkinter as tk
    from tkinter import ttk

    today = date.today()
    try:
        selected = date.fromisoformat(report_day(variable.get()))
    except ValueError:
        selected = None
    current = selected or today
    popup = tk.Toplevel(entry)
    popup.withdraw()
    popup.transient(entry.winfo_toplevel())
    popup.title(f"{label} date")
    popup.resizable(False, False)
    body = ttk.Frame(popup, padding=8)
    body.pack()

    def finish(day):
        variable.set(day.strftime("%d.%m.") + f"{day.year:04d}" if day else "")
        popup.destroy()
        entry.focus_set()

    def show(offset):
        nonlocal current
        year, month = divmod(current.year * 12 + current.month - 1 + offset, 12)
        if not 1 <= year <= 9999:
            return
        current = date(year, month + 1, 1)
        title.configure(text=current.strftime("%B ") + str(year))
        weeks = calendar.Calendar().monthdayscalendar(year, month + 1)
        for i, button in enumerate(buttons):
            number = weeks[i // 7][i % 7] if i // 7 < len(weeks) else 0
            if not number:
                button.grid_remove()
                continue
            day = current.replace(day=number)
            button.configure(text=str(number), command=lambda d=day: finish(d))
            button.state(["pressed" if day == selected else "!pressed"])
            button.grid()

    title = ttk.Label(body, anchor="center")
    title.grid(row=0, column=2, columnspan=3, sticky="ew")
    for col, text, delta in ((0, "<<", -12), (1, "<", -1), (5, ">", 1), (6, ">>", 12)):
        ttk.Button(body, text=text, width=4, command=lambda d=delta: show(d)).grid(
            row=0, column=col, pady=4
        )
    for col, name in enumerate(("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")):
        ttk.Label(body, text=name).grid(row=1, column=col, pady=3)
    buttons = []
    for i in range(42):
        button = ttk.Button(body, width=4)
        button.grid(row=2 + i // 7, column=i % 7)
        buttons.append(button)
    ttk.Button(body, text="Today", command=lambda: finish(today)).grid(
        row=8, column=0, columnspan=3, sticky="ew", pady=(6, 0)
    )
    ttk.Button(body, text="Clear", command=lambda: finish(None)).grid(
        row=8, column=4, columnspan=3, sticky="ew", pady=(6, 0)
    )
    popup.bind("<Escape>", lambda _: popup.destroy())
    popup.update_idletasks()
    for row in range(2, 8):
        body.rowconfigure(row, minsize=buttons[0].winfo_reqheight())
    show(0)
    popup.update_idletasks()
    width = popup.winfo_reqwidth()
    height = popup.winfo_reqheight()
    x = min(entry.winfo_rootx(), popup.winfo_screenwidth() - width - 12)
    y = entry.winfo_rooty() + entry.winfo_height() + 32
    if y + height > popup.winfo_screenheight() - 50:
        y = entry.winfo_rooty() - height - 38
    popup.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
    popup.deiconify()
    popup.grab_set()
    popup.focus_set()
