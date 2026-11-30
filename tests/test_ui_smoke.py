"""Builds every screen against a fake Tkinter so UI code paths run in CI
(headless Linux has no display). Real-window testing happens on Windows."""

import sys
import types
from unittest import mock

import pytest


class _Widget(mock.MagicMock):
    def __init__(self, *a, **k):
        super().__init__()

    def winfo_width(self):
        return 800

    def winfo_ismapped(self):
        return True

    def _get_child_mock(self, **kw):
        return mock.MagicMock(**kw)


class _StringVar:
    def __init__(self, master=None, value=""):
        self.v = value

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


def _fake_tk():
    tk = types.ModuleType("tkinter")
    for name in ("Tk", "Toplevel", "Canvas", "Text", "Listbox"):
        setattr(tk, name, type(name, (_Widget,), {}))
    tk.StringVar = _StringVar
    ttk = types.ModuleType("tkinter.ttk")
    for name in ("Frame", "Label", "Button", "Entry", "Combobox", "Treeview", "Scrollbar",
                 "Notebook", "LabelFrame", "Radiobutton", "Style"):
        setattr(ttk, name, type(name, (_Widget,), {}))
    tk.ttk = ttk
    mods = {"tkinter": tk, "tkinter.ttk": ttk}
    for sub in ("messagebox", "simpledialog", "filedialog"):
        m = mock.MagicMock()
        setattr(tk, sub, m)
        mods[f"tkinter.{sub}"] = m
    return mods


@pytest.fixture
def ui(monkeypatch, tmp_path):
    for k in [k for k in sys.modules if k.startswith("dukaanpro.ui")]:
        monkeypatch.delitem(sys.modules, k)
    monkeypatch.setattr(sys, "modules", {**sys.modules, **_fake_tk()})
    from dukaanpro.ui import app as app_mod
    return app_mod, tmp_path


def test_all_screens_build(ui):
    app_mod, tmp = ui
    from dukaanpro.demo import seed
    from dukaanpro.services import auth

    seed(tmp / "shop.db", country="SA", days=5)
    app = app_mod.App(db_path=tmp / "shop.db")
    for username, password in (("owner", "owner123"), ("cashier", "cash123")):
        app.user = auth.login(app.conn, username, password)
        app.show_main()
        for tab in app.tabs:
            tab.refresh()
    owner = auth.login(app.conn, "owner", "owner123")
    app.user = owner
    app.show_main()
    billing_tab = app.tabs[0]
    from dukaanpro.services import products
    billing_tab.cart.add(products.search(app.conn, "Milk")[0], 2)
    billing_tab.refresh()
    billing_tab.checkout()
    from dukaanpro.services import billing
    assert billing.recent_invoices(app.conn, 1)[0]["grand_total"] == 1300
    app.on_close()
