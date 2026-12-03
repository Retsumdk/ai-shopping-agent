"""Money is a Decimal in one currency; a naive datetime is never stored (D-16, D-41)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from shopping_agent.models.money import Money, ensure_aware, quantise


def test_amount_is_quantised_to_cents() -> None:
    assert Money(amount=Decimal("19.999"), currency="usd").amount == Decimal("20.00")


def test_currency_is_normalised() -> None:
    assert Money(amount=Decimal("10"), currency=" eur ").currency == "EUR"


def test_float_money_is_refused() -> None:
    with pytest.raises(ValueError, match="floats are not money"):
        Money(amount=19.99, currency="USD")  # type: ignore[arg-type]


def test_unknown_currency_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown currency"):
        Money(amount=Decimal("10"), currency="XYZ")


def test_money_is_frozen() -> None:
    price = Money(amount=Decimal("10"), currency="USD")
    with pytest.raises(ValueError):
        price.amount = Decimal("1")


def test_a_decimal_string_is_accepted_and_quantised() -> None:
    """A form or a feed sends text; it becomes a two-place Decimal, never a float."""
    price = Money.model_validate({"amount": "120.005", "currency": "usd"})
    assert price.amount == Decimal("120.01")
    assert price.currency == "USD"


def test_cross_currency_arithmetic_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot add"):
        Money(amount=Decimal("10"), currency="USD") + Money(amount=Decimal("10"), currency="EUR")
    with pytest.raises(ValueError, match="cannot subtract"):
        Money(amount=Decimal("10"), currency="USD") - Money(amount=Decimal("10"), currency="EUR")


def test_same_currency_arithmetic_exact() -> None:
    assert Money(amount=Decimal("10.10"), currency="USD") + Money(amount=Decimal("0.20"), currency="USD") == Money(
        amount=Decimal("10.30"), currency="USD"
    )


def test_quantise_rejects_nonsense() -> None:
    with pytest.raises(ValueError):
        quantise("not-a-number")


@pytest.mark.parametrize(
    "value", [datetime(2026, 1, 1), datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=-5)))]
)
def test_ensure_aware(value: datetime) -> None:
    if value.tzinfo is None:
        with pytest.raises(ValueError, match="timezone-aware"):
            ensure_aware(value)
    else:
        assert ensure_aware(value).tzinfo is UTC
