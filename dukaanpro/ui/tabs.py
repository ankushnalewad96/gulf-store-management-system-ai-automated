"""Products, customers, purchases, bills, reports, AI and settings screens."""

import json
import threading
import tkinter as tk
from datetime import date, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .. import backup, licensing, whatsapp
from ..ai import assistant, bill_scan, forecast, insights
from ..i18n import LANGUAGES, language, t
from ..money import fmt, from_minor, to_minor
from ..services import ServiceError, auth, billing, customers, products, purchases, reports
from ..settings import COUNTRY_PRESETS, Settings
from .common import PAD, FormDialog, fill, safe, selected_id, table, text_window


class BaseTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app, self.conn = app, app.conn
        self.settings = Settings(self.conn)
        self.cur = self.settings.get("currency")

    def refresh(self):
        pass


def _toolbar(parent):
    bar = ttk.Frame(parent)
    bar.pack(fill="x", **PAD)
    return bar


# ------------------------------------------------------------------ products
class ProductsTab(BaseTab):
    def __init__(self, master, app):
        super().__init__(master, app)
        bar = _toolbar(self)
        self.q = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.q, width=30)
        e.pack(side="left")
        e.bind("<KeyRelease>", lambda ev: self.refresh())
        ttk.Button(bar, text=t("new"), command=self.new).pack(side="left", padx=4)
        ttk.Button(bar, text=t("edit"), command=self.edit).pack(side="left", padx=4)
        ttk.Button(bar, text=t("adjust_stock"), command=self.adjust).pack(side="left", padx=4)
        ttk.Button(bar, text="Import Excel", command=self.import_excel).pack(side="left", padx=4)
        self.tree = table(self, [("id", "#", 50), ("name", t("name"), 260), ("barcode", t("barcode"), 120),
                                 ("price", t("price"), 90), ("cost", t("cost"), 90), ("tax", t("tax_rate"), 60),
                                 ("stock", t("stock"), 70), ("reorder", t("reorder_level"), 80)], 20)
        self.tree.bind("<Double-1>", lambda e: self.edit())
        self.refresh()

    def refresh(self):
        rows = products.search(self.conn, self.q.get(), 1000)
        show_cost = self.app.user.can("view_profit")
        fill(self.tree, [(r["id"], r["name"], r["barcode"] or "", fmt(r["price"], self.cur),
                          fmt(r["cost"], self.cur) if show_cost else "-", f"{r['tax_rate_bp'] / 100:g}",
                          f"{r['stock']:g}", f"{r['reorder_level']:g}") for r in rows])

    def _fields(self, p=None):
        g = (lambda k, d="": p[k] if p else d)
        default_tax = COUNTRY_PRESETS[self.settings.get("country")]["default_tax_bp"]
        return [
            ("name", t("name"), g("name"), "text"),
            ("name_local", t("local_name"), g("name_local"), "text"),
            ("barcode", t("barcode"), g("barcode") or "", "text"),
            ("hsn", t("hsn"), g("hsn"), "text"),
            ("unit", t("unit"), g("unit", "pcs"), "choice:pcs|kg|g|l|ml|pack|box|dozen"),
            ("price", t("price"), from_minor(g("price", 0)), "text"),
            ("cost", t("cost"), from_minor(g("cost", 0)), "text"),
            ("tax", t("tax_rate"), g("tax_rate_bp", default_tax) / 100, "text"),
            ("reorder_level", t("reorder_level"), g("reorder_level", 0), "text"),
        ] + ([] if p else [("stock", t("stock"), 0, "text")])

    @staticmethod
    def _convert(v):
        return dict(name=v["name"], name_local=v["name_local"], barcode=v["barcode"], hsn=v["hsn"],
                    unit=v["unit"] or "pcs", price=to_minor(v["price"]), cost=to_minor(v["cost"] or 0),
                    tax_rate_bp=round(float(v["tax"] or 0) * 100),
                    reorder_level=float(v["reorder_level"] or 0))

    def new(self):
        def ok(v):
            data = self._convert(v)
            products.add_product(self.conn, data.pop("name"), data.pop("price"), actor=self.app.user,
                                 stock=float(v["stock"] or 0), **data)
            self.refresh()
        FormDialog(self, t("new"), self._fields(), ok)

    def edit(self):
        pid = selected_id(self.tree)
        if pid is None:
            return
        p = products.get(self.conn, pid)

        def ok(v):
            products.update_product(self.conn, pid, actor=self.app.user, **self._convert(v))
            self.refresh()
        FormDialog(self, t("edit"), self._fields(p), ok)

    @safe
    def adjust(self):
        pid = selected_id(self.tree)
        if pid is None:
            return
        q = simpledialog.askfloat(t("adjust_stock"), "+ / - quantity", parent=self)
        if q:
            note = simpledialog.askstring(t("reason"), t("reason"), parent=self) or ""
            products.adjust_stock(self.conn, pid, q, note, actor=self.app.user)
            self.refresh()

    @safe
    def import_excel(self):
        """Columns: name, price, cost, tax_percent, stock, barcode, unit, hsn, reorder_level."""
        path = filedialog.askopenfilename(filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        from openpyxl import load_workbook
        ws = load_workbook(path, read_only=True).active
        rows = list(ws.iter_rows(values_only=True))
        head = [str(h or "").strip().lower() for h in rows[0]]
        count = 0
        for r in rows[1:]:
            d = dict(zip(head, r))
            if not d.get("name"):
                continue
            products.add_product(
                self.conn, str(d["name"]), to_minor(d.get("price") or 0), actor=self.app.user,
                stock=float(d.get("stock") or 0), cost=to_minor(d.get("cost") or 0),
                tax_rate_bp=round(float(d.get("tax_percent") or 0) * 100),
                barcode=str(d["barcode"]) if d.get("barcode") else None,
                unit=str(d.get("unit") or "pcs"), hsn=str(d.get("hsn") or ""),
                reorder_level=float(d.get("reorder_level") or 0))
            count += 1
        messagebox.showinfo(t("info"), f"Imported {count} products.")
        self.refresh()


# ------------------------------------------------------------------ customers
class CustomersTab(BaseTab):
    def __init__(self, master, app):
        super().__init__(master, app)
        bar = _toolbar(self)
        self.q = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.q, width=30)
        e.pack(side="left")
        e.bind("<KeyRelease>", lambda ev: self.refresh())
        for label, cmd in ((t("new"), self.new), (t("receive_payment"), self.pay),
                           (t("statement"), self.statement), (t("remind_whatsapp"), self.remind),
                           ("Remind all", self.remind_all)):
            ttk.Button(bar, text=label, command=cmd).pack(side="left", padx=4)
        self.tree = table(self, [("id", "#", 50), ("name", t("name"), 240), ("phone", t("phone"), 140),
                                 ("limit", t("credit_limit"), 110), ("bal", t("balance"), 120)], 20)
        self.refresh()

    def refresh(self):
        fill(self.tree, [(r["id"], r["name"], r["phone"], fmt(r["credit_limit"], self.cur),
                          fmt(r["balance"], self.cur)) for r in customers.search(self.conn, self.q.get(), 2000)])

    def new(self):
        def ok(v):
            customers.add_customer(self.conn, v["name"], v["phone"], actor=self.app.user,
                                   tax_id=v["tax_id"], address=v["address"],
                                   credit_limit=to_minor(v["limit"] or 0))
            self.refresh()
        FormDialog(self, t("new"), [("name", t("name"), "", "text"), ("phone", t("phone"), "", "text"),
                                    ("tax_id", "GSTIN / VAT no.", "", "text"),
                                    ("address", "Address", "", "text"),
                                    ("limit", t("credit_limit") + " (0 = none)", 0, "text")], ok)

    @safe
    def pay(self):
        cid = selected_id(self.tree)
        if cid is None:
            return
        amt = simpledialog.askstring(t("receive_payment"),
                                     f"{t('balance')}: {fmt(customers.balance(self.conn, cid), self.cur)}",
                                     parent=self)
        if amt:
            customers.record_payment(self.conn, cid, to_minor(amt), actor=self.app.user)
            self.refresh()

    def statement(self):
        cid = selected_id(self.tree)
        if cid is None:
            return
        c = customers.get(self.conn, cid)
        lines = [f"{c['name']}  {c['phone']}", ""]
        for r in customers.statement(self.conn, cid):
            lines.append(f"{r['created_at'][:16]}  {r['kind']:<11} {fmt(r['amount'], self.cur):>14}  "
                         f"{r['invoice_no'] or ''} {r['note']}")
        lines += ["", f"{t('balance')}: {fmt(customers.balance(self.conn, cid), self.cur)}"]
        text_window(self, t("statement"), "\n".join(lines))

    def _remind(self, c, bal):
        msg = whatsapp.reminder_message(self.conn, c["name"], bal, language())
        whatsapp.open_chat(c["phone"], msg, self.settings.get("whatsapp_country_code"))

    @safe
    def remind(self):
        cid = selected_id(self.tree)
        if cid is None:
            return
        c = customers.get(self.conn, cid)
        bal = customers.balance(self.conn, cid)
        if not c["phone"] or bal <= 0:
            raise ServiceError("Customer needs a phone number and a pending balance.")
        self._remind(c, bal)

    def remind_all(self):
        """Opens one WhatsApp chat per debtor - owner presses Send in each."""
        debt = [d for d in customers.debtors(self.conn) if d["phone"]]
        if debt and messagebox.askyesno(t("confirm"), f"Open WhatsApp for {len(debt)} customers?"):
            for i, d in enumerate(debt):
                self.after(i * 2500, lambda d=d: self._remind(d, d["balance"]))


# ------------------------------------------------------------------ purchases
class PurchasesTab(BaseTab):
    def __init__(self, master, app):
        super().__init__(master, app)
        self.items: list[dict] = []
        bar = _toolbar(self)
        ttk.Label(bar, text=t("supplier")).pack(side="left")
        self.sup_var = tk.StringVar()
        self.sup_box = ttk.Combobox(bar, textvariable=self.sup_var, width=25)
        self.sup_box.pack(side="left", padx=4)
        ttk.Button(bar, text="+", width=3, command=self.new_supplier).pack(side="left")
        ttk.Label(bar, text=t("bill_no")).pack(side="left", padx=(12, 0))
        self.bill_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.bill_var, width=14).pack(side="left", padx=4)
        bar2 = _toolbar(self)
        ttk.Button(bar2, text=t("add"), command=self.add_item).pack(side="left", padx=4)
        ttk.Button(bar2, text=t("scan_bill"), command=self.scan).pack(side="left", padx=4)
        ttk.Button(bar2, text=t("reorder") + " →", command=self.from_reorder).pack(side="left", padx=4)
        ttk.Button(bar2, text=t("remove"), command=self.remove).pack(side="left", padx=4)
        ttk.Button(bar2, text=t("save_purchase"), command=self.save).pack(side="right", padx=4)
        self.tree = table(self, [("n", "#", 40), ("item", t("item"), 280), ("qty", t("qty"), 80),
                                 ("cost", t("cost"), 100), ("note", "", 220)], 18)
        self.refresh()

    def refresh(self):
        self._sups = {s["name"]: s["id"] for s in purchases.suppliers(self.conn)}
        self.sup_box["values"] = list(self._sups)
        fill(self.tree, [(i, products.get(self.conn, it["product_id"])["name"] if it["product_id"] else "?",
                          f"{it['qty']:g}", fmt(it["cost"], self.cur), it.get("note", ""))
                         for i, it in enumerate(self.items)])

    def new_supplier(self):
        def ok(v):
            purchases.add_supplier(self.conn, v["name"], v["phone"], v["tax_id"], actor=self.app.user)
            self.refresh()
            self.sup_var.set(v["name"])
        FormDialog(self, t("supplier"), [("name", t("name"), "", "text"), ("phone", t("phone"), "", "text"),
                                         ("tax_id", "GSTIN / VAT no.", "", "text")], ok)

    def _product_choices(self):
        return {f"{p['name']} (#{p['id']})": p["id"] for p in products.all_active(self.conn)}

    def add_item(self):
        choices = self._product_choices()

        def ok(v):
            pid = choices.get(v["product"])
            if not pid:
                raise ServiceError("Pick a product.")
            self.items.append({"product_id": pid, "qty": float(v["qty"]), "cost": to_minor(v["cost"])})
            self.refresh()
        FormDialog(self, t("add"), [("product", t("item"), "", "choice:" + "|".join(choices)),
                                    ("qty", t("qty"), 1, "text"), ("cost", t("cost"), 0, "text")], ok)

    def remove(self):
        i = selected_id(self.tree)
        if i is not None:
            self.items.pop(i)
            self.refresh()

    def from_reorder(self):
        for s in forecast.reorder_suggestions(self.conn):
            if s["order_qty"] > 0:
                cost = products.get(self.conn, s["product_id"])["cost"]
                self.items.append({"product_id": s["product_id"], "qty": s["order_qty"], "cost": cost,
                                   "note": f"AI: {s['per_day']:g}/day"})
        self.refresh()

    def scan(self):
        path = filedialog.askopenfilename(filetypes=[("Images", "*.jpg *.jpeg *.png")])
        if not path:
            return

        def work():
            try:
                draft = bill_scan.read_bill(self.conn, path)
                self.after(0, lambda: self._apply_scan(draft))
            except Exception as e:  # noqa: BLE001
                self.after(0, lambda: messagebox.showerror(t("error"), str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _apply_scan(self, draft):
        if draft.get("bill_no"):
            self.bill_var.set(draft["bill_no"])
        if draft.get("supplier") and draft["supplier"] in self._sups:
            self.sup_var.set(draft["supplier"])
        unmatched = []
        for it in draft["items"]:
            if it["product_id"]:
                self.items.append({"product_id": it["product_id"], "qty": it["qty"], "cost": it["cost"],
                                   "note": f"bill: {it['bill_name']} ({it['confidence']:.0%})"})
            else:
                unmatched.append(it["bill_name"])
        self.refresh()
        messagebox.showinfo(t("scan_bill"), "Check every line before saving."
                            + (f"\n\nAdd these as new products first:\n" + "\n".join(unmatched) if unmatched else ""))

    @safe
    def save(self):
        purchases.record_purchase(self.conn, self.items, self._sups.get(self.sup_var.get()),
                                  self.bill_var.get(), actor=self.app.user)
        self.items.clear()
        self.bill_var.set("")
        self.refresh()
        self.app.on_data_changed()
        messagebox.showinfo(t("info"), "Stock updated.")


# ------------------------------------------------------------------ invoices
class InvoicesTab(BaseTab):
    def __init__(self, master, app, billing_tab):
        super().__init__(master, app)
        self.billing_tab = billing_tab
        bar = _toolbar(self)
        self.q = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.q, width=30)
        e.pack(side="left")
        e.bind("<KeyRelease>", lambda ev: self.refresh())
        ttk.Button(bar, text="View / Reprint", command=self.view).pack(side="left", padx=4)
        ttk.Button(bar, text=t("void_bill"), command=self.void).pack(side="left", padx=4)
        self.tree = table(self, [("id", "#", 50), ("no", "No.", 130), ("date", "Date", 140),
                                 ("cust", t("customer"), 190), ("total", t("total"), 110),
                                 ("mode", t("payment_mode"), 80), ("status", "", 80),
                                 ("zatca", "ZATCA", 80)], 20)
        self.tree.bind("<Double-1>", lambda e: self.view())
        self.refresh()

    def refresh(self):
        kinds = {"381": "credit note", "383": "debit note"}
        fill(self.tree, [(r["id"], r["number"], r["created_at"][:16], r["customer"],
                          fmt(r["grand_total"], self.cur), r["payment_mode"],
                          kinds.get(r["doc_type"], r["status"]), r["zatca_status"])
                         for r in billing.recent_invoices(self.conn, 500, self.q.get())])

    def view(self):
        iid = selected_id(self.tree)
        if iid is not None:
            self.billing_tab.show_invoice(billing.load_invoice(self.conn, iid))

    @safe
    def void(self):
        iid = selected_id(self.tree)
        if iid is None:
            return
        reason = simpledialog.askstring(t("void_bill"), t("reason"), parent=self)
        if reason:
            billing.void_invoice(self.conn, iid, reason, actor=self.app.user)
            self.refresh()
            self.app.on_data_changed()


# ------------------------------------------------------------------ reports
class ReportsTab(BaseTab):
    def __init__(self, master, app):
        super().__init__(master, app)
        bar = _toolbar(self)
        self.period = tk.StringVar(value="today")
        for key in ("today", "this_week", "this_month"):
            ttk.Radiobutton(bar, text=t(key), value=key, variable=self.period,
                            command=self.refresh).pack(side="left", padx=4)
        ttk.Button(bar, text=t("export_excel"), command=self.export).pack(side="right")
        self.summary = ttk.Label(self, font=("Segoe UI", 12), justify="left")
        self.summary.pack(anchor="w", **PAD)
        self.tree = table(self, [("name", t("item"), 280), ("qty", t("qty"), 80),
                                 ("rev", t("sales"), 120), ("profit", t("profit"), 120)], 12)
        self.chart = tk.Canvas(self, height=160, bg="white", highlightthickness=0)
        self.chart.pack(fill="x", **PAD)
        self.refresh()

    def _range(self):
        today = date.today()
        return {"today": (today, today), "this_week": (today - timedelta(days=6), today),
                "this_month": (today.replace(day=1), today)}[self.period.get()]

    def refresh(self):
        a, b = self._range()
        s = reports.sales_summary(self.conn, a, b)
        show_profit = self.app.user.can("view_profit")
        text = (f"{t('sales')}: {fmt(s['sales'], self.cur)}   {t('bills')}: {s['bills']}   "
                f"{t('tax')}: {fmt(s['tax'], self.cur)}   {t('collected')}: {fmt(s['collected'], self.cur)}   "
                f"{t('on_credit')}: {fmt(s['on_credit'], self.cur)}")
        if show_profit:
            text += f"   {t('profit')}: {fmt(s['profit'], self.cur)}"
        self.summary.configure(text=text)
        fill(self.tree, [(r["name"], f"{r['qty']:g}", fmt(r["revenue"], self.cur),
                          fmt(r["profit"], self.cur) if show_profit else "-")
                         for r in reports.top_products(self.conn, a, b, 50)], key=lambda r: r[0])
        self._draw_chart()

    def _draw_chart(self):
        c = self.chart
        c.delete("all")
        data = reports.sales_by_day(self.conn, 30)
        w = max(c.winfo_width(), 600)
        h, top = 160, max([d["sales"] for d in data] + [1])
        bw = w / len(data)
        for i, d in enumerate(data):
            bh = (h - 30) * d["sales"] / top
            c.create_rectangle(i * bw + 2, h - 20 - bh, (i + 1) * bw - 2, h - 20, fill="#2f7d4f", width=0)
            if i % 5 == 0:
                c.create_text(i * bw + bw / 2, h - 8, text=d["date"][5:], font=("Segoe UI", 7))
        c.create_text(8, 8, anchor="nw", text=f"{t('sales')} - 30 days (max {fmt(top, self.cur)})",
                      font=("Segoe UI", 8))

    @safe
    def export(self):
        from openpyxl import Workbook
        path = filedialog.asksaveasfilename(defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        a, b = self._range()
        wb = Workbook()
        ws = wb.active
        ws.title = "Bills"
        ws.append(["No.", "Date", "Customer", "Taxable", "Tax", "Discount", "Total", "Paid", "Mode", "Status"])
        for r in self.conn.execute(
                "SELECT i.*, COALESCE(c.name,'') AS cname FROM invoices i LEFT JOIN customers c "
                "ON c.id=i.customer_id WHERE i.created_at BETWEEN ? AND ? ORDER BY i.id",
                (f"{a} 00:00:00", f"{b} 23:59:59")):
            ws.append([r["number"], r["created_at"], r["cname"], float(from_minor(r["subtotal"])),
                       float(from_minor(r["tax_total"])), float(from_minor(r["discount"])),
                       float(from_minor(r["grand_total"])), float(from_minor(r["paid"])),
                       r["payment_mode"], r["status"]])
        ws2 = wb.create_sheet("Tax summary")
        ws2.append(["Rate %", "Taxable", "Tax"])
        for r in reports.tax_summary(self.conn, a, b):
            ws2.append([r["tax_rate_bp"] / 100, float(from_minor(r["taxable"])), float(from_minor(r["tax"]))])
        wb.save(path)
        messagebox.showinfo(t("info"), f"Saved {path}")


# ------------------------------------------------------------------ AI
class AITab(BaseTab):
    def __init__(self, master, app):
        super().__init__(master, app)
        bar = _toolbar(self)
        self.q = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.q, width=70)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda ev: self.ask())
        ttk.Button(bar, text=t("ask"), command=self.ask).pack(side="left", padx=4)
        ttk.Label(self, text=t("ask_placeholder"), foreground="#666").pack(anchor="w", padx=8)
        self.out = tk.Text(self, height=10, wrap="word", font=("Segoe UI", 11))
        self.out.pack(fill="x", **PAD)
        bar2 = _toolbar(self)
        ttk.Button(bar2, text=t("insights"), command=self.show_insights).pack(side="left", padx=4)
        ttk.Button(bar2, text=t("reorder"), command=self.show_reorder).pack(side="left", padx=4)
        ttk.Button(bar2, text=t("daily_report"), command=self.show_report).pack(side="left", padx=4)
        ttk.Button(bar2, text=t("send_report"), command=self.send_report).pack(side="left", padx=4)
        self.show_insights()

    def _write(self, text):
        self.out.delete("1.0", "end")
        self.out.insert("1.0", text)

    def ask(self):
        question = self.q.get().strip()
        if not question:
            return
        self._write("…")
        # Offline answers are instant; cloud AI answers run on a thread with its own
        # DB connection (sqlite connections can't be shared across threads).
        offline = assistant.answer_offline(self.conn, question)
        if offline is not None:
            self._write(offline)
        else:
            threading.Thread(target=lambda: self._threaded_answer(question), daemon=True).start()

    def _threaded_answer(self, question):
        from .. import db
        conn = db.connect(self.app.db_path)
        try:
            ans = assistant.answer(conn, question)
        finally:
            conn.close()
        self.after(0, lambda: self._write(ans))

    def show_insights(self):
        self._write("\n\n".join("• " + tip for tip in insights.all_insights(self.conn)))

    def show_reorder(self):
        rows = forecast.reorder_suggestions(self.conn, only_urgent=False)
        self._write("\n".join(("⚠️ " if r["urgent"] else "• ") + forecast.explain(r) for r in rows)
                    or "Not enough sales history yet.")

    def show_report(self):
        self._write(insights.daily_report(self.conn))

    def send_report(self):
        phone = self.settings.get("owner_whatsapp") or self.settings.get("shop_phone")
        if not phone:
            phone = simpledialog.askstring(t("phone"), "Your WhatsApp number", parent=self)
            if not phone:
                return
            self.settings.set("owner_whatsapp", phone)
        whatsapp.open_chat(phone, insights.daily_report(self.conn),
                           self.settings.get("whatsapp_country_code"))


# ------------------------------------------------------------------ settings
class SettingsTab(BaseTab):
    FIELDS = [("shop_name", "shop_name"), ("shop_name_local", "local_name"), ("shop_address", "Address"),
              ("shop_phone", "phone"), ("shop_tax_id", "GSTIN / VAT no."),
              ("shop_state_code", "GST state code (India)"), ("shop_city", "City"),
              ("shop_crn", "Commercial Reg. no. (KSA)"), ("upi_id", "UPI ID (India)"),
              ("invoice_prefix", "Invoice prefix"), ("receipt_footer", "Receipt footer"),
              ("owner_whatsapp", "Owner WhatsApp")]

    def __init__(self, master, app):
        super().__init__(master, app)
        canvas = ttk.Frame(self, padding=10)
        canvas.pack(fill="both", expand=True)
        shop = ttk.LabelFrame(canvas, text=t("shop_name"), padding=8)
        shop.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.vars = {}
        for i, (key, label) in enumerate(self.FIELDS):
            ttk.Label(shop, text=t(label)).grid(row=i, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(self.settings.get(key, "") or ""))
            ttk.Entry(shop, textvariable=v, width=36).grid(row=i, column=1, pady=2)
            self.vars[key] = v
        r = len(self.FIELDS)
        ttk.Label(shop, text=t("country")).grid(row=r, column=0, sticky="w")
        self.country = tk.StringVar(value=self.settings.get("country"))
        ttk.Combobox(shop, textvariable=self.country, values=list(COUNTRY_PRESETS), state="readonly",
                     width=6).grid(row=r, column=1, sticky="w")
        ttk.Label(shop, text=t("language")).grid(row=r + 1, column=0, sticky="w")
        self.lang = tk.StringVar(value=self.settings.get("language"))
        ttk.Combobox(shop, textvariable=self.lang, values=list(LANGUAGES), state="readonly",
                     width=6).grid(row=r + 1, column=1, sticky="w")
        ttk.Label(shop, text="Print format").grid(row=r + 2, column=0, sticky="w")
        self.fmt = tk.StringVar(value=self.settings.get("print_format"))
        ttk.Combobox(shop, textvariable=self.fmt, values=["thermal58", "thermal80", "a4"], state="readonly",
                     width=10).grid(row=r + 2, column=1, sticky="w")
        ttk.Label(shop, text=t("ai_key")).grid(row=r + 3, column=0, sticky="w")
        self.ai_key = tk.StringVar(value=self.settings.get("ai_api_key"))
        ttk.Entry(shop, textvariable=self.ai_key, width=36, show="*").grid(row=r + 3, column=1)
        ttk.Button(shop, text=t("save"), command=self.save).grid(row=r + 4, column=1, sticky="e", pady=8)

        right = ttk.Frame(canvas)
        right.grid(row=0, column=1, sticky="nsew", padx=6, pady=6)
        lic = ttk.LabelFrame(right, text=t("license"), padding=8)
        lic.pack(fill="x", pady=4)
        self.lic_lbl = ttk.Label(lic, text=app.license.message, wraplength=320)
        self.lic_lbl.pack(anchor="w")
        mid = ttk.Entry(lic, width=30)
        mid.insert(0, licensing.machine_id())
        mid.configure(state="readonly")
        ttk.Label(lic, text=t("machine_id")).pack(anchor="w", pady=(6, 0))
        mid.pack(anchor="w")
        ttk.Label(lic, text=t("enter_key")).pack(anchor="w", pady=(6, 0))
        self.key = tk.StringVar()
        ttk.Entry(lic, textvariable=self.key, width=44).pack(anchor="w")
        ttk.Button(lic, text=t("activate"), command=self.activate).pack(anchor="e", pady=4)

        bk = ttk.LabelFrame(right, text=t("backup_now"), padding=8)
        bk.pack(fill="x", pady=4)
        ttk.Label(bk, text=t("backup_folder"), wraplength=320).pack(anchor="w")
        self.bdir = tk.StringVar(value=self.settings.get("backup_dir"))
        row = ttk.Frame(bk)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=self.bdir, width=34).pack(side="left")
        ttk.Button(row, text="…", width=3, command=self.pick_dir).pack(side="left")
        brow = ttk.Frame(bk)
        brow.pack(anchor="e", pady=4)
        ttk.Button(brow, text="Restore from backup…", command=self.restore).pack(side="left", padx=4)
        ttk.Button(brow, text=t("backup_now"), command=self.backup).pack(side="left")

        users = ttk.LabelFrame(right, text=t("users"), padding=8)
        users.pack(fill="both", expand=True, pady=4)
        self.users = tk.Listbox(users, height=6)
        self.users.pack(fill="both", expand=True)
        urow = ttk.Frame(users)
        urow.pack(anchor="e", pady=4)
        ttk.Button(urow, text="Enable / disable", command=self.toggle_user).pack(side="left", padx=4)
        ttk.Button(urow, text=t("add_user"), command=self.add_user).pack(side="left")
        self._load_users()

    def _load_users(self):
        self.users.delete(0, "end")
        self._user_rows = list(auth.list_users(self.conn))
        for u in self._user_rows:
            self.users.insert("end", f"{u['username']} ({u['role']}){'' if u['active'] else ' - disabled'}")

    @safe
    def save(self):
        auth.require(self.app.user, "settings")
        for key, var in self.vars.items():
            self.settings.set(key, var.get().strip())
        if self.country.get() != self.settings.get("country"):
            self.settings.apply_country(self.country.get())
        self.settings.set("language", self.lang.get())
        self.settings.set("print_format", self.fmt.get())
        self.settings.set("ai_api_key", self.ai_key.get().strip())
        messagebox.showinfo(t("info"), "Saved. Restart the app to apply language/country changes.")

    @safe
    def activate(self):
        st = licensing.verify_key(self.key.get())
        if not st.valid:
            raise ServiceError(st.message)
        self.settings.set("license_key", self.key.get().strip())
        self.app.license = st
        self.lic_lbl.configure(text=st.message)
        messagebox.showinfo(t("license"), st.message)

    def pick_dir(self):
        d = filedialog.askdirectory()
        if d:
            self.bdir.set(d)

    @safe
    def backup(self):
        folder = self.bdir.get().strip()
        if not folder:
            raise ServiceError("Choose a backup folder first.")
        self.settings.set("backup_dir", folder)
        path = backup.backup_now(self.conn, folder, int(self.settings.get("backup_keep", 30)))
        self.settings.set("last_backup", licensing.now_iso())
        messagebox.showinfo(t("info"), f"Backup saved:\n{path}")

    @safe
    def toggle_user(self):
        sel = self.users.curselection()
        if not sel:
            return
        u = self._user_rows[sel[0]]
        auth.set_active(self.conn, self.app.user, u["id"], not u["active"])
        self._load_users()

    @safe
    def restore(self):
        auth.require(self.app.user, "settings")
        path = filedialog.askopenfilename(initialdir=self.bdir.get() or None,
                                          filetypes=[("DukaanPro backup", "*.db")])
        if not path or not messagebox.askyesno(
                t("confirm"), "Replace ALL current data with this backup?\n"
                              "A safety backup of the current data is made first."):
            return
        safety = Path(self.app.db_path).parent / "before-restore"
        backup.backup_now(self.conn, safety, keep=5)
        self.app.restore_database(path)

    @safe
    def add_user(self):
        auth.require(self.app.user, "manage_users")

        def ok(v):
            auth.create_user(self.conn, v["username"], v["password"], v["role"], v["full_name"],
                             actor=self.app.user)
            self._load_users()
        FormDialog(self, t("add_user"), [("username", t("username"), "", "text"),
                                         ("full_name", t("name"), "", "text"),
                                         ("password", t("password"), "", "password"),
                                         ("role", t("role"), "cashier", "choice:cashier|manager|owner")], ok)


# ------------------------------------------------------------------ ZATCA (Saudi Arabia)
class ZatcaTab(BaseTab):
    """Shop address for e-invoices, Phase 2 onboarding and reporting status."""

    ADDRESS = [("shop_crn", "Commercial Registration (CRN)"), ("shop_street", "Street"),
               ("shop_building_no", "Building no. (4 digits)"), ("shop_district", "District"),
               ("shop_city", "City"), ("shop_postal_code", "Postal code (5 digits)")]

    def __init__(self, master, app):
        super().__init__(master, app)
        from ..services import zatca_service
        self.zs = zatca_service
        wrap = ttk.Frame(self, padding=10)
        wrap.pack(fill="both", expand=True)

        addr = ttk.LabelFrame(wrap, text="National address on invoices", padding=8)
        addr.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.vars = {}
        for i, (key, label) in enumerate(self.ADDRESS):
            ttk.Label(addr, text=label).grid(row=i, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(self.settings.get(key, "") or ""))
            ttk.Entry(addr, textvariable=v, width=30).grid(row=i, column=1, pady=2)
            self.vars[key] = v
        ttk.Button(addr, text=t("save"), command=self.save).grid(row=len(self.ADDRESS), column=1, sticky="e", pady=6)

        ob = ttk.LabelFrame(wrap, text="Phase 2 onboarding", padding=8)
        ob.grid(row=0, column=1, sticky="nsew", padx=6, pady=6)
        self.status = ttk.Label(ob, text="", wraplength=360)
        self.status.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        ttk.Label(ob, text="Environment").grid(row=1, column=0, sticky="w")
        self.env = tk.StringVar(value=self.settings.get("zatca_env", "simulation") or "simulation")
        ttk.Combobox(ob, textvariable=self.env, values=["sandbox", "simulation", "production"],
                     state="readonly", width=12).grid(row=1, column=1, sticky="w")
        ttk.Label(ob, text="OTP from Fatoora portal").grid(row=2, column=0, sticky="w")
        self.otp = tk.StringVar()
        ttk.Entry(ob, textvariable=self.otp, width=14).grid(row=2, column=1, sticky="w")
        ttk.Button(ob, text="Onboard this device", command=self.onboard).grid(row=3, column=1, sticky="e", pady=6)
        ttk.Button(ob, text="Report pending invoices now", command=self.report).grid(row=4, column=1, sticky="e")

        self.tree = table(self, [("id", "#", 50), ("no", "No.", 140), ("date", "Date", 140),
                                 ("resp", "ZATCA rejected - reason", 520)], 8)
        self.refresh()

    def refresh(self):
        pending = self.zs.pending_count(self.conn)
        self.status.configure(text=f"{self.zs.status_text(self.settings)}\nWaiting to be reported: {pending}")
        rows = []
        for r in self.zs.rejected(self.conn):
            try:
                from ..compliance.fatoora import summarize
                reason = summarize(json.loads(r["zatca_response"]))
            except (ValueError, TypeError):
                reason = r["zatca_response"]
            rows.append((r["id"], r["number"], r["created_at"][:16], reason.replace("\n", " | ")[:300]))
        fill(self.tree, rows)

    @safe
    def save(self):
        auth.require(self.app.user, "settings")
        for key, var in self.vars.items():
            self.settings.set(key, var.get().strip())
        problems = self.zs.seller(self.settings).problems()
        messagebox.showinfo(t("info"), "Saved." + ("\n\nStill needed:\n- " + "\n- ".join(problems)
                                                     if problems else ""))

    def _run_in_thread(self, title, work):
        win = tk.Toplevel(self)
        win.title(title)
        box = tk.Text(win, width=90, height=24, font=("Consolas", 9))
        box.pack(fill="both", expand=True, padx=8, pady=8)

        def log(msg):
            self.after(0, lambda: (box.insert("end", str(msg) + "\n"), box.see("end")))

        def runner():
            from .. import db
            conn = db.connect(self.app.db_path)
            try:
                work(conn, log)
            except Exception as e:  # noqa: BLE001
                log(f"\nERROR: {e}")
            finally:
                conn.close()
                self.after(0, self.refresh)
        threading.Thread(target=runner, daemon=True).start()

    @safe
    def onboard(self):
        auth.require(self.app.user, "settings")
        otp, env = self.otp.get().strip(), self.env.get()
        if not otp:
            raise ServiceError("Enter the OTP from the Fatoora portal (sandbox accepts 123345).")
        if env == "production" and not messagebox.askyesno(
                t("confirm"), "Onboard for PRODUCTION? Real invoices will be reported to ZATCA."):
            return
        self._run_in_thread("ZATCA onboarding", lambda conn, log: self.zs.onboard(
            Settings(conn), otp, env, log=log))

    def report(self):
        self._run_in_thread("ZATCA reporting", lambda conn, log: log(
            self.zs.report_pending(conn, Settings(conn))))
