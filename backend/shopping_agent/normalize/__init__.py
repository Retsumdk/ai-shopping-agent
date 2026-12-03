"""Units, currency, sizes, colours, materials, categories and dedupe.

This package is the *commerce-data* half of the product: it reads :class:`OfferRecord` objects and
turns what a source said into typed, comparable facts. Nothing here imports the agent or the API
(enforced by the import-linter contract), so the same code can run in the browser demo.
"""

from __future__ import annotations

from .categories import CategoryMatch, Playbook, classify, load_playbook, playbooks
from .colours import (
    Colour,
    colour_family,
    in_family,
    normalise_colour,
)
from .colours import (
    equivalent as equivalent_colours,
)
from .currency import (
    CurrencyError,
    IllustrativeRate,
    MissingRate,
    RateTable,
    StaleRate,
    load_rate_table,
    rate_table_from_mapping,
)
from .dedupe import (
    DedupeResult,
    DuplicateGroup,
    IdentityError,
    NormalisedOffer,
    canonical_url,
    dedupe,
    gtin_is_valid,
    market_count,
    normalise_gtin,
    normalise_record,
)
from .materials import (
    Composition,
    FibreComponent,
    MaterialError,
    is_complete_labelling,
    parse_composition,
)
from .sizes import (
    NoEquivalent,
    Size,
    SizeBand,
    SizeError,
    SizeScale,
    SizeSystem,
    alpha_band,
    convert_size,
    parse_size,
)
from .sizes import (
    equivalent as equivalent_sizes,
)
from .units import (
    Measurement,
    MeasurementRange,
    UnitError,
    cm_to_inches,
    kg_to_pounds,
    parse_measurement,
    parse_range,
    to_cm,
    to_kg,
)

__all__ = [
    "CategoryMatch",
    "Colour",
    "Composition",
    "CurrencyError",
    "DedupeResult",
    "DuplicateGroup",
    "FibreComponent",
    "IdentityError",
    "IllustrativeRate",
    "MaterialError",
    "Measurement",
    "MeasurementRange",
    "MissingRate",
    "NoEquivalent",
    "NormalisedOffer",
    "Playbook",
    "RateTable",
    "Size",
    "SizeBand",
    "SizeError",
    "SizeScale",
    "SizeSystem",
    "alpha_band",
    "StaleRate",
    "UnitError",
    "canonical_url",
    "classify",
    "cm_to_inches",
    "colour_family",
    "convert_size",
    "dedupe",
    "equivalent_colours",
    "equivalent_sizes",
    "gtin_is_valid",
    "in_family",
    "is_complete_labelling",
    "kg_to_pounds",
    "load_playbook",
    "load_rate_table",
    "market_count",
    "normalise_colour",
    "normalise_gtin",
    "normalise_record",
    "parse_composition",
    "parse_measurement",
    "parse_range",
    "parse_size",
    "playbooks",
    "rate_table_from_mapping",
    "to_cm",
    "to_kg",
]
