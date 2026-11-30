"""Seller tool: create your signing keys and issue license keys to customers.

    python tools/license_admin.py init
        -> creates license_private.key (KEEP SECRET, never commit) and prints the
           public key to paste into dukaanpro/licensing.py (PUBLIC_KEY_B64)

    python tools/license_admin.py issue --name "Sharma Kirana" --machine 1A2B3C4D5E6F7A8B \
        --days 365 --plan yearly
        -> prints a license key to send to the customer

Use --machine "*" for a key that works on any computer (e.g. multi-branch plans).
"""

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dukaanpro import licensing  # noqa: E402

KEY_FILE = Path("license_private.key")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    iss = sub.add_parser("issue")
    iss.add_argument("--name", required=True)
    iss.add_argument("--machine", required=True, help='machine id shown in the app, or "*"')
    iss.add_argument("--days", type=int, default=0, help="0 = lifetime")
    iss.add_argument("--plan", default="standard")
    iss.add_argument("--features", default="ai,whatsapp,multi_user")
    args = ap.parse_args()

    if args.cmd == "init":
        if KEY_FILE.exists():
            sys.exit(f"{KEY_FILE} already exists - refusing to overwrite your signing key.")
        priv, pub = licensing.generate_keypair()
        KEY_FILE.write_text(priv)
        print(f"Private key saved to {KEY_FILE.resolve()} (back it up, never share it).")
        print(f"Public key (paste into dukaanpro/licensing.py):\n{pub}")
        return

    priv = KEY_FILE.read_text().strip()
    payload = {
        "n": args.name,
        "m": args.machine.upper() if args.machine != "*" else "*",
        "e": (date.today() + timedelta(days=args.days)).isoformat() if args.days else "",
        "p": args.plan,
        "f": [f for f in args.features.split(",") if f],
    }
    print(licensing.sign_key(priv, payload))


if __name__ == "__main__":
    main()
