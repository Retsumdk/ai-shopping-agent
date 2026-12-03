"""Ids sort by age, carry their table and never collide under load."""

from __future__ import annotations

import re

import pytest

from shopping_agent.models.ids import PREFIXES, id_prefix, new_id

PATTERN = re.compile(r"^[a-z]{3}_[0-9a-hjkmnp-tv-z]{22}$")


def test_every_entity_kind_has_a_prefix() -> None:
    assert set(PREFIXES.values()) == {
        "usr", "psp", "msn", "rqv", "prd", "var", "ofr", "ful", "obs", "clm", "rnk", "hnd",
    }


@pytest.mark.parametrize("kind", sorted(PREFIXES))
def test_shape_and_prefix(kind: str) -> None:
    identifier = new_id(kind)
    assert PATTERN.match(identifier), identifier
    assert id_prefix(identifier) == PREFIXES[kind]


def test_ids_sort_by_creation_time() -> None:
    early = new_id("offer", now_ms=1_700_000_000_000)
    late = new_id("offer", now_ms=1_700_000_001_000)
    assert early < late


def test_five_thousand_ids_are_unique() -> None:
    assert len({new_id("product") for _ in range(5_000)}) == 5_000


def test_unknown_kind_is_refused() -> None:
    with pytest.raises(ValueError):
        new_id("unicorn")


def test_out_of_range_timestamp_is_refused() -> None:
    with pytest.raises(ValueError):
        new_id("product", now_ms=-1)


def test_malformed_id_has_no_prefix() -> None:
    assert id_prefix("nonsense") == ""
