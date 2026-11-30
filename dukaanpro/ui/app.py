"""Main window, first-run setup and login."""

import threading
import tkinter as tk
from tkinter import messagebox, ttk

from .. import APP_NAME, __version__, backup, db, licensing
from ..i18n import LANGUAGES, set_language, t
from ..services import ServiceError, auth
from ..settings import COUNTRY_PRESETS, Settings
from .billing_tab import BillingTab
from .common import FONT, PAD
from .tabs import (AITab, CustomersTab, InvoicesTab, ProductsTab, PurchasesTab, ReportsTab,
                   SettingsTab, ZatcaTab)


class App(tk.Tk):
    def __init__(self, db_path=None):
        super().__init__()
        self.db_path = db_path or (db.default_data_dir() / "dukaanpro.db")
        self.conn = db.connect(self.db_path)
        self.settings = Settings(self.conn)
        set_language(self.settings.get("language"))
        self.title(f"{APP_NAME} {__version__}")
        self.geometry("1180x720")
        self.minsize(980, 600)
        self.option_add("*Font", FONT)
        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Treeview", rowheight=26)
        self.user = None
        self.license = licensing.check(self.settings)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        if not auth.has_users(self.conn):
            self.show_setup()
        else:
            self.show_login()

    def clear(self):
        for w in self.winfo_children():
            w.destroy()

    # ---------- first run ----------
    def show_setup(self):
        self.clear()
        f = ttk.Frame(self, padding=30)
        f.place(relx=0.5, rely=0.5, anchor="center")
        ttk.Label(f, text=t("setup_title"), font=("Segoe UI", 16, "bold")).grid(columnspan=2, pady=10)
        vals = {k: tk.StringVar() for k in ("shop", "user", "pw")}
        country = tk.StringVar(value="AE")
        lang = tk.StringVar(value="en")
        rows = [(t("shop_name"), ttk.Entry(f, textvariable=vals["shop"], width=32)),
                (t("country"), ttk.Combobox(f, textvariable=country, values=list(COUNTRY_PRESETS),
                                            state="readonly", width=8)),
                (t("language"), ttk.Combobox(f, textvariable=lang, values=list(LANGUAGES),
                                             state="readonly", width=8)),
                (t("owner_account") + " - " + t("username"), ttk.Entry(f, textvariable=vals["user"], width=32)),
                (t("password"), ttk.Entry(f, textvariable=vals["pw"], width=32, show="*"))]
        for i, (label, w) in enumerate(rows, start=1):
            ttk.Label(f, text=label).grid(row=i, column=0, sticky="w", **PAD)
            w.grid(row=i, column=1, sticky="w", **PAD)

        def start():
            try:
                if not vals["shop"].get().strip():
                    raise ServiceError("Enter your shop name.")
                auth.create_user(self.conn, vals["user"].get(), vals["pw"].get(), "owner", "Owner")
            except ServiceError as e:
                messagebox.showerror(t("error"), str(e))
                return
            self.settings.set("shop_name", vals["shop"].get().strip())
            self.settings.apply_country(country.get())
            self.settings.set("language", lang.get())
            set_language(lang.get())
            self.show_login()

        ttk.Button(f, text=t("start"), command=start).grid(row=len(rows) + 1, column=1, sticky="e", pady=12)

    # ---------- login ----------
    def show_login(self):
        self.clear()
        self.user = None
        f = ttk.Frame(self, padding=30)
        f.place(relx=0.5, rely=0.5, anchor="center")
        ttk.Label(f, text=self.settings.get("shop_name"), font=("Segoe UI", 18, "bold")).grid(columnspan=2)
        ttk.Label(f, text=self.license.message, foreground="#a33" if not self.license.valid else "#286")\
            .grid(columnspan=2, pady=(0, 12))
        u, p = tk.StringVar(), tk.StringVar()
        ttk.Label(f, text=t("username")).grid(row=2, column=0, sticky="w", **PAD)
        eu = ttk.Entry(f, textvariable=u, width=26)
        eu.grid(row=2, column=1, **PAD)
        ttk.Label(f, text=t("password")).grid(row=3, column=0, sticky="w", **PAD)
        ep = ttk.Entry(f, textvariable=p, width=26, show="*")
        ep.grid(row=3, column=1, **PAD)
        eu.focus_set()

        def go(event=None):
            try:
                self.user = auth.login(self.conn, u.get(), p.get())
            except ServiceError as e:
                messagebox.showerror(t("error"), str(e))
                return
            self.show_main()

        ep.bind("<Return>", go)
        ttk.Button(f, text=t("login"), command=go).grid(row=4, column=1, sticky="e", pady=10)

    # ---------- main ----------
    def show_main(self):
        self.clear()
        header = ttk.Frame(self)
        header.pack(fill="x", padx=8, pady=(6, 0))
        ttk.Label(header, text=self.settings.get("shop_name"), font=("Segoe UI", 13, "bold")).pack(side="left")
        ttk.Button(header, text=t("logout"), command=self.show_login).pack(side="right")
        ttk.Label(header, text=f"{self.user.username} ({self.user.role})   |   {self.license.message}")\
            .pack(side="right", padx=10)

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tabs = []
        billing_tab = BillingTab(nb, self)
        nb.add(billing_tab, text=t("tab_billing"))
        self.tabs.append(billing_tab)
        plan = [("tab_products", ProductsTab, "edit_products"), ("tab_customers", CustomersTab, "customers"),
                ("tab_purchases", PurchasesTab, "purchases"), ("tab_reports", ReportsTab, "reports"),
                ("tab_ai", AITab, "ai"), ("tab_settings", SettingsTab, "settings")]
        for key, cls, perm in plan:
            if self.user.can(perm):
                tab = cls(nb, self)
                nb.add(tab, text=t(key))
                self.tabs.append(tab)
        if self.settings.get("country") == "SA" and self.user.can("settings"):
            zt = ZatcaTab(nb, self)
            nb.add(zt, text="ZATCA")
            self.tabs.append(zt)
        inv = InvoicesTab(nb, self, billing_tab)
        nb.insert(1, inv, text=t("tab_invoices"))
        self.tabs.append(inv)
        nb.bind("<<NotebookTabChanged>>", lambda e: self._refresh_current(nb))
        if not self.license.valid:
            messagebox.showwarning(t("license"), t("trial_expired"))
        self.after(3000, self.auto_backup)
        if not getattr(self, "_reporting", False):
            self._reporting = True
            self.after(10_000, self.auto_report)

    def _refresh_current(self, nb):
        widget = self.nametowidget(nb.select())
        if hasattr(widget, "refresh"):
            widget.refresh()

    def on_data_changed(self):
        pass  # tabs refresh when opened

    def auto_backup(self):
        folder = self.settings.get("backup_dir")
        if folder and backup.due(self.settings.get("last_backup")):
            try:
                backup.backup_now(self.conn, folder, int(self.settings.get("backup_keep", 30)))
                self.settings.set("last_backup", licensing.now_iso())
            except OSError:
                pass  # e.g. USB drive not plugged in; try again next start
        self.after(6 * 3600 * 1000, self.auto_backup)

    def auto_report(self):
        """Saudi Phase 2: report signed invoices in the background every 5 minutes."""
        from ..services import zatca_service

        if zatca_service.phase2_active(self.settings) and zatca_service.pending_count(self.conn):
            def work():
                conn = db.connect(self.db_path)
                try:
                    zatca_service.report_pending(conn, Settings(conn))
                except Exception:  # noqa: BLE001 - retried on the next run
                    pass
                finally:
                    conn.close()
            threading.Thread(target=work, daemon=True).start()
        self.after(5 * 60 * 1000, self.auto_report)

    def restore_database(self, backup_file):
        """Swap in a backup, then go back to the login screen."""
        self.conn.close()
        try:
            backup.restore(backup_file, self.db_path)
        finally:
            self.conn = db.connect(self.db_path)
            self.settings = Settings(self.conn)
        messagebox.showinfo(t("info"), "Backup restored. Please log in again.")
        self.show_login()

    def on_close(self):
        self.auto_backup_on_exit()
        self.conn.close()
        self.destroy()

    def auto_backup_on_exit(self):
        folder = self.settings.get("backup_dir")
        if folder:
            try:
                backup.backup_now(self.conn, folder, int(self.settings.get("backup_keep", 30)))
                self.settings.set("last_backup", licensing.now_iso())
            except OSError:
                pass


def main():
    App().mainloop()
