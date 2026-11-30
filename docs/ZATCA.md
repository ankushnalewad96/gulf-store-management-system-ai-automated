# Saudi Arabia: ZATCA (Fatoora) e-invoicing

ZATCA Phase 2 now covers small shops too (Wave 25: taxable turnover above SAR 187,500,
deadline 1 February 2027). DukaanPro implements both phases.

## What's implemented
| | |
|---|---|
| Phase 1 | Simplified tax invoice with Base64 TLV QR (tags 1-5) on every receipt |
| XML | UBL 2.1 simplified invoice (388), credit note (381), debit note (383), compact XML |
| Chain | Invoice hash (SHA-256 of canonical XML without signature/QR), PIH chain, ICV, UUID |
| Signing | ECDSA secp256k1 signature, XAdES signed properties, embedded certificate, QR tags 6-9 |
| Onboarding | Key + CSR in ZATCA format → compliance CSID → compliance checks (388/381/383) → production CSID |
| Reporting | Signed invoices are queued and reported automatically every 5 minutes (works offline, catches up later) |
| Cancelling | Cancelling a bill in KSA issues a signed **credit note** referencing the original |
| Screens | ZATCA tab: national address, onboarding with OTP, pending count, rejected invoices with reasons |

## Step 1 — test the signing against the ZATCA sandbox (do this first)
No registration needed:
```
python tools/zatca.py check
```
It onboards a fake shop on ZATCA's public developer sandbox and submits a signed invoice,
credit note and debit note. ZATCA replies with PASSED, or with error/warning codes
(e.g. `BR-KSA-…`, `SIGNATURE…`). **This could not be run while building the app (no access
to ZATCA's servers from the build machine), so run it before selling.** If something fails,
the error code tells you exactly which rule; most fixes are in `dukaanpro/compliance/zatca.py`.

## Step 2 — onboard a real shop
1. In DukaanPro set the country to **SA**, then on the **ZATCA** tab fill in the national
   address: CRN, street, 4-digit building no., district, city, 5-digit postal code. VAT number
   goes in Settings (15 digits, starts and ends with 3).
2. The shop owner logs into **fatoora.zatca.gov.sa**, chooses *Onboard new solution unit/device*
   and generates an **OTP** (valid 1 hour).
3. ZATCA tab → environment **simulation** first (test on ZATCA's simulation portal), enter the
   OTP → **Onboard this device**. Then repeat with **production** when ready.

Or from the command line: `python tools/zatca.py onboard --env production --otp 123456`

## Notes
- Each computer that issues invoices is a separate device (EGS unit) and needs its own onboarding.
- The private key and certificate are stored in the shop's database; keep backups private.
- 0% lines use exemption code `VATEX-SA-35` (medicines/medical equipment). Change
  `DEFAULT_ZERO_RATE` in `zatca.py` if a shop sells other zero-rated goods.
- Tax-registered B2B customers need *standard* invoices (clearance, not reporting). DukaanPro
  issues simplified (B2C) invoices; add clearance before selling to wholesalers.

## UAE
UAE e-invoicing (Peppol via an Accredited Service Provider) becomes mandatory in phases from 2027
(businesses under AED 50m: appoint an ASP by 31 March 2027, go live 1 July 2027). It covers B2B and
B2G; retail B2C receipts are currently out of scope, so a baqala selling to the public is not affected yet.
