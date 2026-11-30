"""Shared widgets and helpers for the Tkinter UI."""

import functools
import tkinter as tk
from tkinter import messagebox, ttk

from ..i18n import is_rtl, t
from ..services import ServiceError

FONT = ("Segoe UI", 10)
FONT_BIG = ("Segoe UI", 16, "bold")
PAD = {"padx": 6, "pady": 4}


def safe(fn):
    """Show ServiceErrors (and unexpected errors) as a message box instead of crashing."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ServiceError as e:
            messagebox.showerror(t("error"), str(e))
        except Exception as e:  # noqa: BLE001 - last-resort guard for the shop counter
            messagebox.showerror(t("error"), f"{type(e).__name__}: {e}")
    return wrapper


def side() -> str:
    return "right" if is_rtl() else "left"


def anchor() -> str:
    return "e" if is_rtl() else "w"


def table(parent, columns: list[tuple[str, str, int]], height: int = 15) -> ttk.Treeview:
    """columns: [(id, heading, width)]. Returns a Treeview with a scrollbar."""
    frame = ttk.Frame(parent)
    frame.pack(fill="both", expand=True, **PAD)
    tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=height)
    for cid, heading, width in columns:
        tree.heading(cid, text=heading)
        tree.column(cid, width=width, anchor=anchor() if width > 120 else "center")
    sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    return tree


def fill(tree: ttk.Treeview, rows, key=lambda r: r[0]) -> None:
    tree.delete(*tree.get_children())
    for r in rows:
        tree.insert("", "end", iid=str(key(r)), values=r)


def selected_id(tree: ttk.Treeview) -> int | None:
    sel = tree.selection()
    return int(sel[0]) if sel else None


class FormDialog(tk.Toplevel):
    """Simple modal form. fields: [(key, label, default, kind)] kind in text/password/choice:a|b."""

    def __init__(self, parent, title: str, fields, on_ok):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.resizable(False, False)
        self.vars, self.on_ok = {}, on_ok
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both")
        for row, (key, label, default, kind) in enumerate(fields):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky=anchor(), **PAD)
            var = tk.StringVar(value="" if default is None else str(default))
            if kind.startswith("choice:"):
                w = ttk.Combobox(body, textvariable=var, values=kind[7:].split("|"), state="readonly")
            else:
                w = ttk.Entry(body, textvariable=var, width=34, show="*" if kind == "password" else "")
            w.grid(row=row, column=1, sticky="ew", **PAD)
            if row == 0:
                w.focus_set()
            self.vars[key] = var
        btns = ttk.Frame(body)
        btns.grid(row=len(fields), column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text=t("save"), command=self._ok).pack(side="left", padx=4)
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="left", padx=4)
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()

    def _ok(self):
        values = {k: v.get().strip() for k, v in self.vars.items()}
        try:
            self.on_ok(values)
        except ServiceError as e:
            messagebox.showerror(t("error"), str(e), parent=self)
            return
        except ValueError as e:
            messagebox.showerror(t("error"), f"Please check the numbers you entered ({e}).", parent=self)
            return
        self.destroy()


def text_window(parent, title: str, text: str, buttons=()):
    win = tk.Toplevel(parent)
    win.title(title)
    box = tk.Text(win, width=60, height=30, font=("Consolas", 10), wrap="word")
    box.insert("1.0", text)
    box.configure(state="disabled")
    box.pack(fill="both", expand=True, padx=8, pady=8)
    bar = ttk.Frame(win)
    bar.pack(fill="x", padx=8, pady=(0, 8))
    for label, cmd in buttons:
        ttk.Button(bar, text=label, command=cmd).pack(side="left", padx=4)
    ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")
    return win
