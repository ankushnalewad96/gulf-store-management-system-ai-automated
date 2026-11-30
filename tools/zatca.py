"""ZATCA command-line tool.

    python tools/zatca.py check
        Test the signing against ZATCA's public SANDBOX with a sample shop - no
        registration needed. Prints ZATCA's errors/warnings for an invoice, a credit
        note and a debit note. Run this first, after any change to compliance/zatca.py.

    python tools/zatca.py onboard --env simulation --otp 123456
        Onboard THIS shop's database (shop details from Settings) with ZATCA.
        Get the OTP from the Fatoora portal (fatoora.zatca.gov.sa). Use --env production
        when going live.

    python tools/zatca.py report
        Send any signed invoices that haven't been reported yet.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dukaanpro import db  # noqa: E402
from dukaanpro.compliance import fatoora, zatca, zatca_csr  # noqa: E402
from dukaanpro.services import ServiceError, zatca_service  # noqa: E402
from dukaanpro.settings import Settings  # noqa: E402

SANDBOX_SELLER = zatca.Seller("Al Noor Baqala", "399999999900003", "1010010000", "Prince Sultan",
                              "2322", "Al Murabba", "Riyadh", "23333")


def check() -> int:
    key = zatca_csr.new_private_key()
    egs = zatca_csr.EGSUnit(SANDBOX_SELLER.vat, SANDBOX_SELLER.name, "Main Branch", "DukaanPro-Test",
                            "1-DukaanPro|2-1.0|3-sandbox-test", "2322 Prince Sultan, Riyadh")
    api = fatoora.FatooraAPI("sandbox")
    print("1/2 Getting a sandbox compliance certificate...")
    resp = api.compliance_csid(zatca_csr.build_csr(egs, key, "sandbox"), "123345")
    creds = zatca.Credentials(fatoora.certificate_from_token(resp["binarySecurityToken"]), key)
    capi = fatoora.FatooraAPI("sandbox", resp["binarySecurityToken"], resp["secret"])
    print("2/2 Submitting signed sample documents...\n")
    ok = zatca_service.run_compliance_checks(capi, SANDBOX_SELLER, creds)
    print("\nRESULT:", "PASSED" if ok else "FAILED")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    on = sub.add_parser("onboard")
    on.add_argument("--env", choices=list(fatoora.BASE_URLS), default="simulation")
    on.add_argument("--otp", required=True)
    on.add_argument("--branch", default="Main Branch")
    on.add_argument("--db", default=None)
    rp = sub.add_parser("report")
    rp.add_argument("--db", default=None)
    args = ap.parse_args()
    try:
        if args.cmd == "check":
            return check()
        conn = db.connect(args.db)
        settings = Settings(conn)
        if args.cmd == "onboard":
            zatca_service.onboard(settings, args.otp, args.env, args.branch)
        else:
            print(zatca_service.report_pending(conn, settings))
    except (ServiceError, fatoora.FatooraError) as e:
        print("ERROR:", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
