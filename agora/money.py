"""Exact money handling.

All persisted amounts are integer minor units. Floating point money is never accepted.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum


class Currency(StrEnum):
    EUR = "EUR"
    USD = "USD"
    CHF = "CHF"

    @property
    def scale(self) -> int:
        return 2


@dataclass(frozen=True, order=True)
class Money:
    currency: Currency
    minor: int

    def __post_init__(self) -> None:
        if not isinstance(self.minor, int) or isinstance(self.minor, bool):
            raise TypeError("minor must be an integer")
        if self.minor < 0:
            raise ValueError("money amount cannot be negative")

    @classmethod
    def parse(cls, value: str | Decimal, currency: Currency | str) -> Money:
        """Parse a human-readable major-unit amount, rejecting sub-cent precision."""
        ccy = Currency(currency)
        if isinstance(value, float):
            raise TypeError("floating point money is not accepted")
        try:
            amount = value if isinstance(value, Decimal) else Decimal(value)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"invalid {ccy.value} amount: {value!r}") from exc
        if not amount.is_finite():
            raise ValueError("money amount must be finite")
        if amount < 0:
            raise ValueError("money amount cannot be negative")
        exponent = amount.as_tuple().exponent
        if not isinstance(exponent, int) or exponent < -ccy.scale:
            raise ValueError(f"{ccy.value} supports at most {ccy.scale} decimal places")
        minor = int((amount * (10**ccy.scale)).to_integral_value())
        return cls(ccy, minor)

    def format(self) -> str:
        return f"{self.currency.value} {self.minor / 10**self.currency.scale:,.{self.currency.scale}f}"

    def as_decimal(self) -> Decimal:
        return Decimal(self.minor) / (10**self.currency.scale)


def quantize_minor(value: Decimal, currency: Currency | str) -> int:
    """Round a non-negative major-unit calculation to minor units (half up)."""
    ccy = Currency(currency)
    if value < 0:
        raise ValueError("converted amount cannot be negative")
    return int((value * (10**ccy.scale)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_minor(minor: int, currency: Currency | str) -> str:
    return Money(Currency(currency), minor).format()


def parse_minor_text(value: str, currency: Currency | str) -> int:
    return Money.parse(value, currency).minor
