"""Exact retailer link resolution and final revalidation."""

from .revalidate import (
    Handoff,
    Refresh,
    RefreshState,
    VariantLink,
    exact_variant_link,
    final_refresh,
    handoff,
)

__all__ = [
    "Handoff",
    "Refresh",
    "RefreshState",
    "VariantLink",
    "exact_variant_link",
    "final_refresh",
    "handoff",
]
