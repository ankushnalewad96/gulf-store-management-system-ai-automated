"""The billing counter screen - built for speed with a barcode scanner + keyboard."""

import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import invoice_render, whatsapp
from ..ai import voice
from ..i18n import language, t
from ..money import fmt, to_minor
from ..services import ServiceError, billing, customers, products
from ..settings import Settings
from .common import FONT_BIG, PAD, safe, table, text_window


class BillingTab(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app, self.conn = app, app.conn
        self.cart = billing.Cart()
        self.cur = Settings(self.conn).get("currency")
        self._build()

    # ---------- layout ----------
    def _build(self):
        top = ttk.Frame(self)
        top.pack(fill="x", **PAD)
        ttk.Label(top, text=t("scan_or_search")).pack(side="left")
        self.search_var = tk.StringVar()
        self.search = ttk.Combobox(top, textvariable=self.search_var, width=45)
        self.search.pack(side="left", **PAD)
        self.search.bind("<Return>", lambda e: self.add_from_search())
        self.search.bind("<KeyRelease>", self._suggest)
        ttk.Label(top, text=t("qty")).pack(side="left")
        self.qty_var = tk.StringVar(value="1")
        ttk.Entry(top, textvariable=self.qty_var, width=6).pack(side="left", **PAD)
        ttk.Button(top, text=t("add"), command=self.add_from_search).pack(side="left", **PAD)
        ttk.Button(top, text=t("voice"), command=self.voice_bill).pack(side="left", **PAD)

        self.tree = table(self, [("item", t("item"), 320), ("qty", t("qty"), 70),
                                 ("price", t("price"), 100), ("tax", t("tax_rate"), 70),
                                 ("total", t("total"), 110)], height=14)
        self.tree.bind("<Double-1>", lambda e: self.edit_qty())

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", **PAD)
        left = ttk.Frame(bottom)
        left.pack(side="left", fill="y")
        ttk.Label(left, text=t("customer")).grid(row=0, column=0, sticky="w")
        self.cust_var = tk.StringVar(value=t("walk_in"))
        self.cust_box = ttk.Combobox(left, textvariable=self.cust_var, width=30)
        self.cust_box.grid(row=0, column=1, **PAD)
        self.cust_box.bind("<KeyRelease>", self._suggest_customer)
        self.cust_box.bind("<<ComboboxSelected>>", self._pick_customer)
        ttk.Label(left, text=t("discount")).grid(row=1, column=0, sticky="w")
        self.disc_var = tk.StringVar(value="0")
        d = ttk.Entry(left, textvariable=self.disc_var, width=10)
        d.grid(row=1, column=1, sticky="w", **PAD)
        d.bind("<KeyRelease>", lambda e: self.refresh())
        ttk.Label(left, text=t("payment_mode")).grid(row=2, column=0, sticky="w")
        self.mode_var = tk.StringVar(value="cash")
        ttk.Combobox(left, textvariable=self.mode_var, values=["cash", "card", "upi"],
                     state="readonly", width=10).grid(row=2, column=1, sticky="w", **PAD)
        ttk.Label(left, text=t("paid")).grid(row=3, column=0, sticky="w")
        self.paid_var = tk.StringVar()
        ttk.Entry(left, textvariable=self.paid_var, width=12).grid(row=3, column=1, sticky="w", **PAD)

        right = ttk.Frame(bottom)
        right.pack(side="right", fill="y")
        self.total_lbl = ttk.Label(right, text="", font=FONT_BIG)
        self.total_lbl.pack(anchor="e")
        self.tax_lbl = ttk.Label(right, text="")
        self.tax_lbl.pack(anchor="e")
        btns = ttk.Frame(right)
        btns.pack(anchor="e", pady=6)
        ttk.Button(btns, text=t("remove"), command=self.remove_line).pack(side="left", padx=3)
        ttk.Button(btns, text=t("clear"), command=self.clear).pack(side="left", padx=3)
        ttk.Button(btns, text=t("checkout"), command=self.checkout).pack(side="left", padx=3)

        # Global shortcuts only act while the billing tab is on screen.
        self.bind_all("<F2>", lambda e: self._visible() and self.search.focus_set())
        self.bind_all("<F12>", lambda e: self._visible() and self.checkout())
        self.tree.bind("<Delete>", lambda e: self.remove_line())
        for w in (self.tree, self.search):
            w.bind("<Escape>", lambda e: self.clear())
        self._customer_ids = {}
        self.refresh()

    def _visible(self) -> bool:
        return self.winfo_ismapped()

    # ---------- search ----------
    def _suggest(self, event):
        if event.keysym in ("Return", "Up", "Down"):
            return
        rows = products.search(self.conn, self.search_var.get(), 15) if self.search_var.get() else []
        self._matches = {f"{r['name']}  [{fmt(r['price'], self.cur)}]": r for r in rows}
        self.search["values"] = list(self._matches)

    @safe
    def add_from_search(self):
        text = self.search_var.get().strip()
        if not text:
            return
        qty = float(self.qty_var.get() or 1)
        product = products.by_barcode(self.conn, text) or getattr(self, "_matches", {}).get(text)
        if product is None:
            rows = products.search(self.conn, text, 2)
            if len(rows) != 1:
                raise ServiceError(f"Item not found: {text}")
            product = rows[0]
        self.cart.add(product, qty)
        self.search_var.set("")
        self.qty_var.set("1")
        self.refresh()
        self.search.focus_set()

    def _suggest_customer(self, event):
        rows = customers.search(self.conn, self.cust_var.get(), 15)
        self._customer_ids = {f"{r['name']} {r['phone']}".strip(): r["id"] for r in rows}
        self.cust_box["values"] = list(self._customer_ids)

    def _pick_customer(self, event=None):
        self.cart.customer_id = self._customer_ids.get(self.cust_var.get())

    # ---------- cart ----------
    def refresh(self):
        try:
            self.cart.discount = to_minor(self.disc_var.get() or 0)
        except Exception:  # noqa: BLE001 - partially typed number
            self.cart.discount = 0
        calc = billing.compute(self.cart, bool(Settings(self.conn).get("prices_include_tax")))
        self.tree.delete(*self.tree.get_children())
        for i, it in enumerate(calc["items"]):
            self.tree.insert("", "end", iid=str(i), values=(
                it["name"], f"{it['qty']:g}", fmt(it["unit_price"], self.cur),
                f"{it['tax_rate_bp'] / 100:g}%", fmt(it["total"], self.cur)))
        self.total_lbl.configure(text=f"{t('total')}: {fmt(calc['grand_total'], self.cur)}")
        self.tax_lbl.configure(text=f"{t('tax')}: {fmt(calc['tax_total'], self.cur)}")
        self._calc = calc

    def _sel_index(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def remove_line(self):
        i = self._sel_index()
        if i is not None:
            self.cart.remove(i)
            self.refresh()

    @safe
    def edit_qty(self):
        i = self._sel_index()
        if i is None:
            return
        from tkinter import simpledialog
        q = simpledialog.askfloat(t("qty"), self.cart.lines[i].name, parent=self,
                                  initialvalue=self.cart.lines[i].qty, minvalue=0)
        if q is not None:
            self.cart.set_qty(i, q)
            self.refresh()

    def clear(self):
        self.cart.clear()
        self.cust_var.set(t("walk_in"))
        self.disc_var.set("0")
        self.paid_var.set("")
        self.refresh()

    # ---------- checkout ----------
    @safe
    def checkout(self):
        if not self.app.license.valid:
            raise ServiceError(t("trial_expired"))
        self._pick_customer()
        total = self._calc["grand_total"]
        paid = to_minor(self.paid_var.get()) if self.paid_var.get().strip() else total
        inv = billing.checkout(self.conn, self.cart, paid=paid, payment_mode=self.mode_var.get(),
                               actor=self.app.user)
        full = billing.load_invoice(self.conn, inv["id"])
        msg = t("saved_bill", number=inv["number"])
        if inv["change"]:
            msg += "\n" + t("change_due", amount=fmt(inv["change"], self.cur))
        self.clear()
        self.show_invoice(full, msg)
        self.app.on_data_changed()

    def show_invoice(self, inv: dict, header: str = ""):
        receipt = invoice_render.text_receipt(self.conn, inv)

        def do_print():
            try:
                invoice_render.print_text(receipt)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror(t("error"), f"Printing failed: {e}\nTry 'Save PDF'.")

        def do_pdf():
            out = Path(tempfile.gettempdir()) / f"{inv['number']}.pdf"
            page = "a4" if Settings(self.conn).get("print_format") == "a4" else "thermal80"
            invoice_render.pdf(self.conn, inv, out, page)
            import os
            os.startfile(out) if hasattr(os, "startfile") else messagebox.showinfo(t("info"), str(out))

        def do_wa():
            phone = inv.get("customer_phone") or ""
            if not phone:
                from tkinter import simpledialog
                phone = simpledialog.askstring(t("phone"), t("phone"), parent=self) or ""
            if phone:
                whatsapp.open_chat(phone, whatsapp.bill_message(self.conn, inv),
                                   Settings(self.conn).get("whatsapp_country_code"))

        text_window(self, inv["number"], (header + "\n\n" if header else "") + receipt,
                    [(t("print"), do_print), (t("save_pdf"), do_pdf), (t("send_whatsapp"), do_wa)])

    # ---------- voice ----------
    def voice_bill(self):
        self.total_lbl.configure(text="🎤 ...")

        def work():
            try:
                text = voice.listen(language())
                self.after(0, lambda: self._apply_voice(text))
            except ImportError:
                self.after(0, lambda: messagebox.showinfo(
                    t("info"), "Install voice support: pip install SpeechRecognition pyaudio"))
                self.after(0, self.refresh)
            except Exception as e:  # noqa: BLE001
                self.after(0, lambda: messagebox.showerror(t("error"), f"Didn't catch that: {e}"))
                self.after(0, self.refresh)

        threading.Thread(target=work, daemon=True).start()

    def _apply_voice(self, text: str):
        found, missing = voice.to_cart_lines(self.conn, text)
        for product, qty in found:
            self.cart.add(product, qty)
        self.refresh()
        if missing:
            messagebox.showwarning(t("voice"), f"Heard: {text}\nNot found: {', '.join(missing)}")
