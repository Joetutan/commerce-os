"""Convert decimal money amounts to provider minor units.

Providers such as Stripe expect integer minor units. Most currencies use two
decimals, but zero-decimal and three-decimal currencies exist, so a blind
`amount * 100` can overcharge or undercharge.
"""

from decimal import ROUND_HALF_UP, Decimal

# ISO 4217 currencies with no minor unit. Stripe treats MGA as zero-decimal
# even though its ISO exponent is one.
ZERO_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    {
        "BIF",
        "CLP",
        "DJF",
        "GNF",
        "ISK",
        "JPY",
        "KMF",
        "KRW",
        "MGA",
        "PYG",
        "RWF",
        "UGX",
        "UYI",
        "VND",
        "VUV",
        "XAF",
        "XOF",
        "XPF",
    }
)

# ISO 4217 currencies with three minor digits.
THREE_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"}
)


def currency_exponent(currency: str) -> int:
    """Return the number of minor-unit digits for `currency`."""
    code = currency.upper()
    if code in ZERO_DECIMAL_CURRENCIES:
        return 0
    if code in THREE_DECIMAL_CURRENCIES:
        return 3
    return 2


def to_minor_units(amount: Decimal, currency: str) -> int:
    """
    Convert a decimal `amount` to integer minor units.
    Raises:
        ValueError: when `amount` is negative.
    """
    if amount < 0:
        raise ValueError("amount must not be negative")

    factor = Decimal(10) ** currency_exponent(currency)
    return int((amount * factor).to_integral_value(rounding=ROUND_HALF_UP))


def from_minor_units(minor: int, currency: str) -> Decimal:
    """Convert integer minor units back to a decimal amount."""
    if minor < 0:
        raise ValueError("minor must not be negative")

    exponent = currency_exponent(currency)
    factor = Decimal(10) ** exponent
    return (Decimal(minor) / factor).quantize(Decimal(1).scaleb(-exponent))
