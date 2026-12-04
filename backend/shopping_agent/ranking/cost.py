"""Delivered cost: ``price + shipping + estimated_tax − known_discount``, and never a made-up zero.

AC-08 is the reason this is its own module. When a shop does not state tax, the total is *not*
price + shipping + 0 - a zero is a claim that tax is nothing, and it is the claim a reader will
act on. So every component carries ``confirmed | estimated | unknown``, an unknown component keeps
its amount empty, and the total is either exact (no unknown component) or explicitly incomplete
with the known minimum printed beside it.

The same rule governs discounts: a struck-through list price is not a discount. Only a discount the
source actually states is subtracted, because a struck-through "was 180" is a marketing number,
not money off.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from ..connectors.base import OfferRecord
from ..models.money import Money, quantise
from .config import RankingConfig


class CostError(ValueError):
    """A cost this module refuses: mixed currencies, a negative component, no price."""


class ComponentStatus(StrEnum):
    """How a component's amount came to be. Ordered from strongest to weakest."""

    CONFIRMED = "confirmed"
    ESTIMATED = "estimated"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Component:
    """One line of the delivered cost, with the reason for its status in words."""

    name: str
    amount: Money | None
    status: ComponentStatus
    basis: str

    @property
    def confirmed(self) -> bool:
        return self.status is ComponentStatus.CONFIRMED

    def sentence(self) -> str:
        if self.amount is None:
            return f"{self.name}: {self.status.value} ({self.basis})"
        return f"{self.name} {self.amount.amount} {self.amount.currency} ({self.status.value})"


@dataclass(frozen=True)
class DeliveredCost:
    """Every component, the exact total when it can be known, and an honest label when it cannot."""

    currency: str
    components: tuple[Component, ...]
    known_total: Money
    total: Money | None
    status: ComponentStatus
    incomplete: bool
    label: str
    note: str

    def component(self, name: str) -> Component:
        for row in self.components:
            if row.name == name:
                return row
        raise KeyError(name)

    @property
    def unknown_components(self) -> tuple[str, ...]:
        return tuple(row.name for row in self.components if row.status is ComponentStatus.UNKNOWN)

    @property
    def exact(self) -> bool:
        return self.total is not None and not self.incomplete

    def as_facts(self) -> dict[str, object]:
        """The fact set ``ranking/constraints.py`` reads for a delivered-cost rule."""
        return {
            "incomplete": self.incomplete,
            "total": self.total.amount if self.total is not None else None,
            "known_total": self.known_total.amount,
            "currency": self.currency,
            "note": self.label,
            "delivered_total_amount": self.total.amount if self.total is not None else None,
            "delivered_known_amount": self.known_total.amount,
            "delivered_currency": self.currency,
            "delivered_complete": not self.incomplete,
            "delivered_status": self.status.value,
        }

    def sentence(self) -> str:
        return f"{self.label}. {self.note}"


def _worst(statuses: tuple[ComponentStatus, ...]) -> ComponentStatus:
    for candidate in (ComponentStatus.UNKNOWN, ComponentStatus.ESTIMATED):
        if candidate in statuses:
            return candidate
    return ComponentStatus.CONFIRMED


def _same_currency(price: Money, others: tuple[Money | None, ...]) -> str:
    for other in others:
        if other is not None and other.currency != price.currency:
            raise CostError(
                f"cannot build one delivered cost from {price.currency} and {other.currency}"
            )
    return price.currency


def delivered_cost(
    price: Money,
    *,
    shipping: Money | None = None,
    shipping_basis: str = "the shop states no delivery cost",
    tax: Money | None = None,
    tax_basis: str = "no tax is stated and no rate is configured for this destination",
    discount: Money | None = None,
    discount_basis: str = "no discount is stated",
    config: RankingConfig | None = None,
    destination: str | None = None,
) -> DeliveredCost:
    """Build the delivered cost from the parts a source actually stated.

    A missing shipping cost is ``unknown``, not free. A tax is ``confirmed`` only when the source
    states an amount; a configured rate produces an ``estimated`` amount and says which rate it
    used. Nothing is ever filled with zero.
    """
    if price.amount < 0:
        raise CostError("a price cannot be negative")
    currency = _same_currency(price, (shipping, tax, discount))
    if shipping is not None and shipping.amount < 0:
        raise CostError("a shipping cost cannot be negative")
    if tax is not None and tax.amount < 0:
        raise CostError("a tax amount cannot be negative")
    if discount is not None and discount.amount < 0:
        raise CostError("a discount cannot be negative")
    if discount is not None and discount.amount > price.amount + (
        shipping.amount if shipping is not None else Decimal("0")
    ):
        raise CostError("a discount larger than the order is not a delivered cost")

    components: list[Component] = [
        Component("price", price, ComponentStatus.CONFIRMED, "the listing states this price")
    ]

    if shipping is None:
        components.append(
            Component("shipping", None, ComponentStatus.UNKNOWN, shipping_basis)
        )
    else:
        components.append(
            Component("shipping", shipping, ComponentStatus.CONFIRMED, shipping_basis)
        )

    if tax is not None:
        components.append(Component("tax", tax, ComponentStatus.CONFIRMED, tax_basis))
    else:
        estimate = config.tax_for(destination) if config is not None else None
        if estimate is None:
            components.append(Component("tax", None, ComponentStatus.UNKNOWN, tax_basis))
        else:
            rate, rate_basis = estimate
            amount = Money(amount=quantise(price.amount * Decimal(str(rate))), currency=currency)
            components.append(
                Component(
                    "tax",
                    amount,
                    ComponentStatus.ESTIMATED,
                    f"estimated at the configured {rate:.1%} rate ({rate_basis})",
                )
            )

    if discount is None:
        components.append(
            Component(
                "discount",
                Money(amount=Decimal("0"), currency=currency),
                ComponentStatus.CONFIRMED,
                f"{discount_basis}; none is applied to this price",
            )
        )
    else:
        components.append(
            Component("discount", discount, ComponentStatus.CONFIRMED, discount_basis)
        )
    known = [row for row in components if row.amount is not None]
    known_total = sum(
        (
            -row.amount.amount if row.name == "discount" and row.amount is not None else row.amount.amount
            for row in known
            if row.amount is not None
        ),
        Decimal("0"),
    )
    known_money = Money(amount=quantise(known_total), currency=currency)
    incomplete = any(row.status is ComponentStatus.UNKNOWN for row in components)
    status = _worst(tuple(row.status for row in components))
    total = None if incomplete else known_money

    if incomplete:
        missing = ", ".join(row.name for row in components if row.status is ComponentStatus.UNKNOWN)
        label = f"at least {known_money.amount} {currency} — {missing} unknown"
        note = (
            "the total is incomplete because "
            + missing
            + (" is not stated" if "," not in missing else " are not stated")
            + "; no zero has been assumed"
        )
    elif status is ComponentStatus.ESTIMATED:
        assert total is not None
        label = f"about {total.amount} {currency}"
        note = "part of this total is an estimate; the label names which component"
    else:
        assert total is not None
        label = f"{total.amount} {currency} delivered"
        note = "every component of this total was stated by the source"

    return DeliveredCost(
        currency=currency,
        components=tuple(components),
        known_total=known_money,
        total=total,
        status=status,
        incomplete=incomplete,
        label=label,
        note=note,
    )


def from_offer(
    record: OfferRecord,
    *,
    config: RankingConfig | None = None,
    destination: str | None = None,
    tax: Money | None = None,
    discount: Money | None = None,
) -> DeliveredCost:
    """The delivered cost of one connector record. A stated shipping cost is confirmed, not free."""
    return delivered_cost(
        record.price,
        shipping=record.delivery_cost,
        shipping_basis=(
            "the listing states this delivery cost"
            if record.delivery_cost is not None
            else "the listing states no delivery cost"
        ),
        tax=tax,
        discount=discount,
        config=config,
        destination=destination,
    )
