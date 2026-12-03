"""Currency conversion with a dated, explicit rate table (D-16, D-41).

A price is only comparable to another price when the rate used to compare them is
written down. ``RateTable`` therefore carries its ``as_of`` moment and its source,
refuses a naive datetime, refuses an unknown currency and refuses to be used as a
live rate when it is marked illustrative. Nothing converts silently at "today's
rate", because a stale conversion is the same class of bug as a stale price.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from ..models.money import CURRENCY_CODES, Money, ensure_aware, utcnow

SAMPLE_RATES = Path(__file__).resolve().parents[1] / "data" / "config" / "rates.sample.json"


class CurrencyError(ValueError):
    """Base class for a conversion this module will not make."""


class MissingRate(CurrencyError):
    """The table has no rate for a currency; it is never treated as 1."""


class StaleRate(CurrencyError):
    """The table is older than the caller's limit."""


class IllustrativeRate(CurrencyError):
    """A sample table was used for a real price without saying so."""


@dataclass(frozen=True)
class RateTable:
    """Units of ``base`` per one unit of each quoted currency."""

    base: str
    as_of: datetime
    rates: Mapping[str, Decimal]
    source: str = "config"
    illustrative: bool = False

    def __post_init__(self) -> None:
        base = self.base.strip().upper()
        if base not in CURRENCY_CODES:
            raise MissingRate(f"unknown base currency: {self.base!r}")
        object.__setattr__(self, "base", base)
        object.__setattr__(self, "as_of", ensure_aware(self.as_of))
        clean: dict[str, Decimal] = {}
        for code, rate in self.rates.items():
            upper = code.strip().upper()
            if upper not in CURRENCY_CODES:
                raise MissingRate(f"unknown currency code in table: {code!r}")
            try:
                value = rate if isinstance(rate, Decimal) else Decimal(str(rate))
            except InvalidOperation as exc:
                raise MissingRate(f"rate for {upper} is not a number: {rate!r}") from exc
            if value <= 0:
                raise MissingRate(f"rate for {upper} must be positive, got {value}")
            clean[upper] = value
        if base not in clean:
            raise MissingRate(f"the table must quote its own base {base}")
        object.__setattr__(self, "rates", clean)

    def rate(self, code: str) -> Decimal:
        upper = code.strip().upper()
        if upper not in self.rates:
            raise MissingRate(f"no {upper} rate in the table as of {self.as_of.isoformat()}")
        return self.rates[upper]

    def age_hours(self, now: datetime | None = None) -> Decimal:
        moment = ensure_aware(now) if now is not None else utcnow()
        seconds = Decimal(str((moment - self.as_of).total_seconds()))
        return (seconds / Decimal(3600)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def ensure_fresh(self, max_age_hours: float, now: datetime | None = None) -> None:
        if self.age_hours(now) > Decimal(str(max_age_hours)):
            raise StaleRate(
                f"rates are {self.age_hours(now)}h old; the limit for this comparison is {max_age_hours}h"
            )

    def ensure_usable(self, allow_illustrative: bool = False) -> None:
        if self.illustrative and not allow_illustrative:
            raise IllustrativeRate(
                "this is an illustrative sample table; pass allow_illustrative=True only for a demo or a test"
            )

    def convert(self, money: Money, target: str, *, allow_illustrative: bool = False) -> Money:
        """Convert ``money`` into ``target`` through the table's base currency."""
        self.ensure_usable(allow_illustrative=allow_illustrative)
        target_code = target.strip().upper()
        if target_code not in CURRENCY_CODES:
            raise MissingRate(f"unknown target currency: {target!r}")
        if money.currency == target_code:
            return money
        in_base = money.amount * self.rate(money.currency)
        converted = in_base / self.rate(target_code)
        return Money(amount=converted.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), currency=target_code)


def rate_table_from_mapping(
    payload: Mapping[str, object], *, source: str = "config", illustrative: bool = False
) -> RateTable:
    """Build a table from a JSON-shaped mapping; every field is required, none is defaulted."""
    base = payload.get("base")
    as_of = payload.get("as_of")
    rates = payload.get("rates")
    if not isinstance(base, str) or not isinstance(as_of, str) or not isinstance(rates, Mapping):
        raise CurrencyError("a rate table needs base, as_of and rates")
    try:
        moment = datetime.fromisoformat(as_of)
    except ValueError as exc:
        raise CurrencyError(f"as_of is not an ISO datetime: {as_of!r}") from exc
    quoted: dict[str, Decimal] = {}
    for code, value in rates.items():
        if not isinstance(code, str) or not isinstance(value, str | int | float | Decimal):
            raise CurrencyError(f"a rate must be code -> number, got {code!r}: {value!r}")
        quoted[code] = Decimal(str(value))
    return RateTable(
        base=base,
        as_of=moment,
        rates=quoted,
        source=str(payload.get("source", source)),
        illustrative=bool(payload.get("illustrative", illustrative)),
    )


def load_rate_table(path: Path | str = SAMPLE_RATES) -> RateTable:
    """Read a rate table from JSON. The shipped sample is illustrative by construction."""
    source = Path(path)
    payload = json.loads(source.read_text(encoding="utf-8"))
    if not isinstance(payload, Mapping):
        raise CurrencyError(f"{source}: a rate table is a JSON object")
    return rate_table_from_mapping(payload)


def same_currency(a: Money, b: Money) -> bool:
    return a.currency == b.currency
