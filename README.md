# DukaanPro — AI store management for Gulf & Indian shops

Windows billing, inventory and udhaar (credit) software for baqalas, groceries, mini-marts
and kirana stores, with built-in AI. Works fully **offline**; an optional AI key unlocks
smarter answers and supplier-bill reading.

## Features

| Area | What it does |
|---|---|
| **Billing** | Barcode scanning, fast search, keyboard shortcuts (F2 search, F12 save), discounts, cash/card/UPI, change calculation, thermal (58/80mm) or A4 printing, PDF |
| **Tax** | UAE VAT 5% with TRN check · Saudi VAT 15% with **ZATCA Phase 1 + Phase 2** (signed XML, automatic reporting, credit notes) · India GST (CGST/SGST/IGST, HSN summary, GSTIN check) |
| **Stock** | Live stock, purchase entries, suppliers, manual adjustments with reasons, low-stock alerts, Excel import |
| **Udhaar** | Customer credit ledger, credit limits, part payments, statements, **WhatsApp reminders** (English / Hindi / Arabic) |
| **Staff** | Owner / manager / cashier logins. Cashiers can't cancel bills, edit prices or see profit. Full audit log |
| **Reports** | Sales, profit, tax summary, top items, 30-day chart, Excel export |
| **Safety** | Automatic backups (point it at a Google Drive folder for cloud backup), one-click restore |
| **Selling it** | 7-day free trial, Ed25519-signed license keys tied to the customer's PC |
| **Languages** | English, हिन्दी, العربية |

### AI features
- **Smart reorder** — predicts daily demand per item and tells you what to order before it runs out
  (Purchases → "Smart reorder →" fills the order for you).
- **Daily WhatsApp report** — sales, profit, udhaar, what to reorder, what isn't selling.
- **Ask in plain language** — "aaj kitna becha?", "who owes me money?", "كم مبيعات اليوم؟".
- **Voice billing** — say "2 kg sugar, do amul butter" and items are added to the bill.
- **Scan supplier bills** — photo of a purchase bill → purchase entry draft (with AI key or Tesseract).
- **Smart insights** — items sold at a loss, dead stock, money stuck in slow items.

## Run it

```bat
pip install -r requirements.txt
python -m dukaanpro --demo     :: optional: demo baqala with 30 days of sales (owner / owner123)
python -m dukaanpro
```

## Build the installer
Run `build.bat` (needs Inno Setup 6). Output: `installer\Output\DukaanProSetup.exe`.
GitHub Actions also builds the installer on every push (Actions tab → artifact `DukaanProSetup`).

**Publish a release:** `git tag v1.0.0 && git push --tags` — the installer is built and attached to a
GitHub Release automatically. The sales website's Download button points to the latest release.

## Sales website
`site/index.html` is a bilingual (English/Arabic) landing page. Edit the `CONFIG` block at the top
(WhatsApp number, email, prices), then turn on GitHub Pages: repo **Settings → Pages → Source: GitHub
Actions**. It deploys automatically on every change to `site/`.

## Before you sell — checklist
1. **Make your license keys:** `python tools/license_admin.py init`, then paste the printed
   public key into `dukaanpro/licensing.py` (`PUBLIC_KEY_B64`). Keep `license_private.key`
   safe and **never** commit it (it's in `.gitignore`).
2. **Issue a key for a customer:** they send the machine ID from Settings → License, then
   `python tools/license_admin.py issue --name "Al Noor Baqala" --machine <ID> --days 365 --plan yearly`.
3. **Set your publisher name and website** at the top of `installer/DukaanPro.iss`.
4. **Code-sign** the exe and installer (otherwise Windows SmartScreen shows "Unknown publisher").
5. **Saudi customers:** run `python tools/zatca.py check` once — it tests the signing against ZATCA's
   public sandbox and prints any rule ZATCA complains about. Then onboard each shop from the ZATCA tab.
   Details: [docs/ZATCA.md](docs/ZATCA.md).
6. **Set your prices and WhatsApp** in `site/index.html` and publish the site.

## Project layout
```
dukaanpro/
  services/     billing, products, customers (udhaar), purchases, reports, auth, audit
  compliance/   gst.py, uae_vat.py, zatca.py (XML/sign/QR), zatca_csr.py, fatoora.py (API)
  ai/           forecast, insights, assistant, voice, bill_scan, llm
  ui/           Tkinter screens
  locales/      en / hi / ar
tools/license_admin.py   seller tool for license keys
tools/zatca.py           ZATCA sandbox check, onboarding, reporting
site/                    sales website (GitHub Pages)
installer/               Inno Setup script + icon
tests/                   pytest suite (runs in CI)
```

## Tests
`python -m pytest -q`
