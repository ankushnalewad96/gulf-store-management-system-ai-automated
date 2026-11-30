# Saudi Arabia (ZATCA / Fatoora) status

## Done in DukaanPro
- **Phase 1 (generation):** simplified tax invoices with the Base64 TLV QR code
  (seller name, VAT number, timestamp, total with VAT, VAT amount). Printed on every receipt
  when the country is set to `SA`.
- **Phase 2 building blocks:** UBL 2.1 XML per invoice, SHA-256 invoice hash, previous invoice
  hash (PIH) chain, invoice counter (ICV), invoice UUID. Stored on each invoice.
- VAT number validation (15 digits, starts and ends with 3).

## Still needed before selling to Phase 2 shops
Phase 2 waves now include small shops (Wave 25: turnover above SAR 187,500, deadline
1 Feb 2027), so this is required to sell in KSA.

1. **Onboarding (per shop / per EGS unit):** generate a CSR with the shop's details, get an OTP
   from the Fatoora portal, request a Compliance CSID, pass compliance checks, get a Production CSID.
2. **Signing:** XAdES-BES signature over the invoice XML using the CSID private key, and add
   QR tags 6-9 (hash, signature, public key, certificate signature).
3. **Reporting:** send each simplified (B2C) invoice to `/invoices/reporting/single` within
   24 hours; clear standard (B2B) invoices via `/invoices/clearance/single` before issuing.
4. Store the signed XML for 6 years.

`dukaanpro/compliance/zatca.py` → `FatooraClient` is where this goes. Test against the
ZATCA developer sandbox first. Many vendors also partner with an existing certified
e-invoicing provider instead of building this themselves — often faster for a small team.

## UAE
UAE e-invoicing (Peppol, via an Accredited Service Provider) is mandatory from 2027 in phases
(businesses under AED 50m: appoint an ASP by 31 Mar 2027, live 1 Jul 2027). It covers B2B/B2G;
B2C receipts are currently out of scope. Plan: export invoices to your ASP's API.
