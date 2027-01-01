"""Amounts are held as integer cents so totals never drift."""
import re
from decimal import ROUND_HALF_UP, Decimal

AMOUNT = re.compile(r"-?(?=\.?\d)(\d{1,3}(,\d{3})+|\d*)(\.\d{0,2})?")


def to_cents(text: str) -> int:
    cleaned = text.strip().replace("$", "")
    if not AMOUNT.fullmatch(cleaned):
        raise ValueError(f"not an amount: {text!r}")
    return int(Decimal(cleaned.replace(",", "")) * 100)


def to_text(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def percentage(cents: int, rate_percent: str) -> int:
    fee = Decimal(cents) * Decimal(rate_percent) / 100
    return int(fee.quantize(Decimal(1), rounding=ROUND_HALF_UP))
