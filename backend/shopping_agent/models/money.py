"""Money and time primitives shared by every entity.

Rules these types enforce, because they were each a defect once:
money is a ``Decimal`` with exactly two places and an ISO-4217 code (D-41),
and every datetime is timezone-aware UTC (D-16) - a naive datetime turns into a
silent timezone bug the moment it reaches a freshness check.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, field_validator

CENT = Decimal("0.01")
CURRENCY_CODES = frozenset(
    ["USD", "EUR", "GBP", "CAD", "AUD", "JPY", "CHF", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "BGN", "TRY", "ILS", "AED", "SAR", "INR", "CNY", "HKD", "SGD", "TWD", "KRW", "THB", "MYR", "IDR", "PHP", "VND", "BRL", "MXN", "ARS", "CLP", "COP", "PEN", "ZAR", "NGN", "EGP", "KES", "MAD", "RUB", "UAH"]  # noqa: E501 - currency table, one literal per line range
)


def quantise(amount: Decimal | str | int) -> Decimal:
    """Return ``amount`` rounded half-up to cents, as a Decimal."""
    try:
        value = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    except InvalidOperation as exc:  # pragma: no cover - defensive
        raise ValueError(f"not a decimal amount: {amount!r}") from exc
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


class Money(BaseModel):
    """An amount in one currency. Never summed across currencies."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    amount: Decimal
    currency: str

    @field_validator("amount", mode="before")
    @classmethod
    def _amount(cls, value: Any) -> Decimal:
        if isinstance(value, float):
            raise ValueError("floats are not money; pass a Decimal or a string")
        return quantise(value)

    @field_validator("currency")
    @classmethod
    def _currency(cls, value: str) -> str:
        code = value.strip().upper()
        if code not in CURRENCY_CODES:
            raise ValueError(f"unknown currency code: {value!r}")
        return code

    def __add__(self, other: Money) -> Money:
        if self.currency != other.currency:
            raise ValueError(f"cannot add {self.currency} to {other.currency}")
        return Money(amount=self.amount + other.amount, currency=self.currency)

    def __sub__(self, other: Money) -> Money:
        if self.currency != other.currency:
            raise ValueError(f"cannot subtract {other.currency} from {self.currency}")
        return Money(amount=self.amount - other.amount, currency=self.currency)

    def is_negative(self) -> bool:
        return self.amount < 0


def utcnow() -> datetime:
    """Now, timezone-aware, in UTC, truncated to microseconds."""
    return datetime.now(tz=UTC)


def ensure_aware(value: datetime) -> datetime:
    """Return ``value`` in UTC, rejecting a naive datetime (D-16)."""
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError("datetime must be timezone-aware; naive values are not stored")
    return value.astimezone(UTC)


AwareDatetime = Annotated[datetime, "timezone-aware UTC datetime"]
