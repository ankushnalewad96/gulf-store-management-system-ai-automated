"""Money helpers.

All amounts are stored as integers in minor units (paise / halalas / fils)
to avoid floating point errors. Tax rates are stored in basis points
(1800 = 18.00%).
"""

from decimal import ROUND_HALF_UP, Decimal

CURRENCIES = {
    "INR": {"symbol": "₹", "decimals": 2},
    "SAR": {"symbol": "SAR ", "decimals": 2},
    "AED": {"symbol": "AED ", "decimals": 2},
}


def to_minor(value) -> int:
    """Convert a user-entered amount like '12.50' or 12.5 to minor units (1250)."""
    d = Decimal(str(value).strip() or "0")
    return int((d * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_minor(minor: int) -> Decimal:
    return (Decimal(int(minor)) / 100).quantize(Decimal("0.01"))


def fmt(minor: int, currency: str = "INR") -> str:
    sym = CURRENCIES.get(currency, {"symbol": currency + " "})["symbol"]
    sign = "-" if minor < 0 else ""
    return f"{sign}{sym}{abs(from_minor(minor)):,.2f}"


def round_div(numerator: int, denominator: int) -> int:
    """Integer division rounded half-up (for positive and negative numbers)."""
    q = Decimal(numerator) / Decimal(denominator)
    return int(q.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def split_tax(amount: int, rate_bp: int, inclusive: bool) -> tuple[int, int]:
    """Return (taxable_value, tax) for an amount.

    inclusive=True means `amount` already contains tax (typical MRP pricing in India).
    """
    if rate_bp <= 0:
        return amount, 0
    if inclusive:
        taxable = round_div(amount * 10000, 10000 + rate_bp)
        return taxable, amount - taxable
    tax = round_div(amount * rate_bp, 10000)
    return amount, tax
