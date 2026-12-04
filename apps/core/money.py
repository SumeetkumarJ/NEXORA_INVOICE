"""Money, quantity and rounding helpers.

Framework-independent on purpose (no Django imports) so it can be unit tested
in isolation. Floats are rejected everywhere: money must be Decimal/str/int.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ZERO = Decimal("0")
HUNDRED = Decimal("100")
_TWO = Decimal("0.01")
_THREE = Decimal("0.001")
_ONE = Decimal("1")

MONEY_MAX_DIGITS = 14
MONEY_DECIMAL_PLACES = 2
QTY_MAX_DIGITS = 14
QTY_DECIMAL_PLACES = 3
RATE_MAX_DIGITS = 5
RATE_DECIMAL_PLACES = 2


def to_decimal(value) -> Decimal:
    """Convert int/str/Decimal/None to Decimal. Floats are rejected."""
    if isinstance(value, Decimal):
        return value
    if value is None or value == "":
        return ZERO
    if isinstance(value, float):
        raise TypeError("float is not allowed for monetary values; use Decimal or str")
    try:
        return Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"Invalid decimal value: {value!r}") from exc


def money(value) -> Decimal:
    """Quantize to 2 decimal places using ROUND_HALF_UP."""
    return to_decimal(value).quantize(_TWO, rounding=ROUND_HALF_UP)


def qty(value) -> Decimal:
    """Quantize to 3 decimal places using ROUND_HALF_UP."""
    return to_decimal(value).quantize(_THREE, rounding=ROUND_HALF_UP)


def round_to_unit(value) -> Decimal:
    """Round to the nearest whole currency unit (half up)."""
    return to_decimal(value).quantize(_ONE, rounding=ROUND_HALF_UP)


# --------------------------------------------------------------------------
# Amount in words
# --------------------------------------------------------------------------
_ONES = [
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine",
    "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen",
    "Seventeen", "Eighteen", "Nineteen",
]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _below_thousand(n: int) -> str:
    parts: list[str] = []
    hundreds, rest = divmod(n, 100)
    if hundreds:
        parts.append(f"{_ONES[hundreds]} Hundred")
    if rest:
        if rest < 20:
            parts.append(_ONES[rest])
        else:
            tens, ones = divmod(rest, 10)
            parts.append(_TENS[tens] + (f" {_ONES[ones]}" if ones else ""))
    return " ".join(parts)


def int_to_words(n: int, system: str = "indian") -> str:
    """Spell out a non-negative integer. system: 'indian' or 'international'."""
    if n < 0:
        raise ValueError("n must be non-negative")
    if n == 0:
        return "Zero"
    if system == "indian":
        scales = [(10**7, "Crore"), (10**5, "Lakh"), (10**3, "Thousand")]
    elif system == "international":
        scales = [(10**9, "Billion"), (10**6, "Million"), (10**3, "Thousand")]
    else:
        raise ValueError("system must be 'indian' or 'international'")
    parts: list[str] = []
    for size, label in scales:
        count, n = divmod(n, size)
        if count:
            parts.append(f"{int_to_words(count, system)} {label}")
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def amount_in_words(
    amount,
    system: str = "indian",
    currency: str = "Rupees",
    subunit: str = "Paise",
) -> str:
    """e.g. 1234.50 -> 'One Thousand Two Hundred Thirty Four Rupees and Fifty Paise Only'."""
    value = money(amount)
    negative = value < 0
    value = abs(value)
    whole = int(value)
    fraction = int((value - whole) * 100)
    text = f"{int_to_words(whole, system)} {currency}"
    if fraction:
        text += f" and {int_to_words(fraction, system)} {subunit}"
    text += " Only"
    return f"Minus {text}" if negative else text
