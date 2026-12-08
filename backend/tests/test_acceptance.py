"""AC-04, AC-05, AC-11 and AC-12, written as acceptances rather than as unit tests.

DESIGN §6 makes a promise about this file and the four others that carry an ``test_ac_NN_`` name:
every acceptance criterion in the QA plan has one test named after it, and
``scripts/check_acceptance.py`` fails the build when one is missing. So each test below restates the
criterion in its own words and proves it at the surface the client uses — the mission service and
the funnel — instead of re-asserting a helper a unit test already covers.

* AC-04 *Market overview displayed*: every count and range is reproducible from the retrieved,
  deduplicated offers.
* AC-05 *One connector fails*: the mission continues, says the coverage is narrower in plain
  words, and offers the retry.
* AC-11 *Final offer refresh changes price/stock*: the hand-off re-reads how old the observation
  is and never calls an old price live; the reader is told to check the shop.
* AC-12 *Exact variant URL unsupported*: the limitation is disclosed, and a link is only called
  exact when the shop's own URL already identifies the variant.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from statistics import median
from typing import Any, cast

import pytest

from shopping_agent.api import missions as mission_module
from shopping_agent.api.missions import MissionService
from shopping_agent.connectors.base import (
    CapabilityManifest,
    Connector,
    ConnectorUnavailable,
    OfferDetail,
    OfferPage,
    OfferRecord,
)
from shopping_agent.connectors.fixture_api import ApiConnector
from shopping_agent.connectors.fixture_feed import FeedConnector
from shopping_agent.connectors.fixture_page import PageConnector
from shopping_agent.handoff import exact_variant_link
from shopping_agent.models.money import Money
from shopping_agent.normalize.dedupe import dedupe

COAT = (
    "I need a black winter coat. I'm 5'3\", usually size S/M, want something warm but not bulky, "
    "preferably wool, below the knee, under $200, and delivered to Washington, DC within one week."
)
NOW = datetime(2026, 12, 7, 18, 0, tzinfo=UTC)


class Clock:
    """A monotonic clock that advances a second per call: normal pacing, no sleeping."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now


class Recording:
    """A real connector that keeps every page it answered, so the test can recount from them."""

    def __init__(self, delegate: Connector) -> None:
        self._delegate = delegate
        self.pages: list[OfferPage] = []

    @property
    def manifest(self) -> CapabilityManifest:
        return self._delegate.manifest

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
        page = self._delegate.search(query, cursor=cursor, page_size=page_size)
        self.pages.append(page)
        return page

    def detail(self, record_id: str) -> OfferDetail:
        return self._delegate.detail(record_id)

    def close(self) -> None:
        self._delegate.close()


class DownApi(ApiConnector):
    """The API shop answers 503 on every search, the failure AC-05 is written about."""

    def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
        raise ConnectorUnavailable("503 from the api search")


def researched(text: str = COAT, *, now: datetime | None = None) -> tuple[MissionService, str]:
    service = MissionService()
    mission = service.create(text, now=now)
    service.answer(mission.mission_id, [], today=(now or NOW).date())
    service.research(mission.mission_id, now=now)
    return service, mission.mission_id


# --- AC-04: every count and range is reproducible from the stored offers --------------------


def test_ac_04_every_market_count_and_range_can_be_recounted_from_the_deduplicated_offers() -> None:
    from shopping_agent.agent.intake import criteria_from_brief, parse_brief
    from shopping_agent.funnel.run import run_funnel
    from shopping_agent.models.entities import Criterion, Priority

    board: list[Criterion] = criteria_from_brief(parse_brief(COAT))
    board.append(Criterion(field="use_case", operator="contains", value="women", priority=Priority.PREFERRED))
    clock = Clock()
    wrappers = [
        Recording(FeedConnector(clock=clock, replay_at=NOW)),
        Recording(ApiConnector(clock=clock, replay_at=NOW)),
        Recording(PageConnector(clock=clock, replay_at=NOW)),
    ]
    run = run_funnel(wrappers, board, now=NOW)

    retrieved: Sequence[OfferRecord] = [
        record for wrapper in wrappers for page in wrapper.pages for record in page.records
    ]
    collapsed = dedupe(retrieved)
    kept = {record.record_id for record in run.filtered.kept}

    # Offers: every listing the shops answered, before anything was filtered.
    assert run.overview.offers == len(retrieved) == collapsed.records_seen
    # Duplicates: the retired repeats of one variant, counted from the same listings.
    assert len(collapsed.groups) < len(retrieved), "the capture carries repeated rows on purpose"
    assert sum(len(group.offers) for group in collapsed.groups) == len(retrieved)
    # Variants: one per distinct identity that survived the rules, never one per listing.
    survivors = [
        group for group in collapsed.groups if any(offer.record.record_id in kept for offer in group.offers)
    ]
    assert run.overview.variants == len(survivors)
    assert len(run.overview.record_ids) == run.overview.variants

    # Ranges: the cheapest surviving listing of each variant, in one currency, recomputed here.
    assert len(run.overview.prices) == 1, "the fixture shops price everything in one currency"
    published = run.overview.prices[0]
    prices = sorted(
        min(offer.record.price.amount for offer in group.offers if offer.record.record_id in kept)
        for group in survivors
    )
    assert published.currency == "USD"
    assert published.lowest == prices[0]
    assert published.highest == prices[-1]
    assert published.median == median(prices)


# --- AC-05: one connector fails ----------------------------------------------------------------


def test_ac_05_a_failed_shop_leaves_the_mission_running_and_says_so_in_plain_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, mission_id = researched()
    healthy: dict[str, Any] = service.overview_payload(mission_id)
    assert healthy["coverage"]["reduced"] is False
    assert healthy["coverage"]["failures"] == []

    monkeypatch.setattr(mission_module, "ApiConnector", DownApi)
    broken, broken_id = researched()
    overview: dict[str, Any] = broken.overview_payload(broken_id)

    # The mission finished: the shops that answered still produce options.
    results: dict[str, Any] = broken.results(broken_id, top=5, now=NOW)
    assert results["items"], "a single failed shop must not empty the mission"
    assert broken.get(broken_id).stage == "researched"

    # The narrowing is named, not silent: which shop, how many answered, and the retry.
    coverage = overview["coverage"]
    assert coverage["reduced"] is True
    assert [row[0] for row in coverage["failures"]] == ["fixture-api"]
    assert "fixture-api" in coverage["note"]
    assert "can be retried" in coverage["note"]
    assert sorted(coverage["ok"]) == ["fixture-feed", "fixture-page"]
    assert "2 of 3 shops answered" in coverage["note"], "the count is said out loud"
    assert any("fixture-api" in reason for reason in overview["reasons"])


# --- AC-11: the price is revalidated before the hand-off ---------------------------------------


def test_ac_11_an_old_price_is_never_called_live_at_the_hand_off() -> None:
    service, mission_id = researched(now=NOW)
    rows = service.evaluate(mission_id, now=NOW)
    assert rows, "the coat mission shortlists at least one option"
    record_id = rows[0].record.record_id

    fresh = cast("dict[str, Any]", service.handoff(mission_id, record_id, now=NOW)["handoff"])
    assert fresh["ready"] is True, "a price read a moment ago may be handed over"
    assert fresh["refresh"]["state"] == "current"
    assert fresh["refresh"]["can_claim_live"] is True

    later = service.handoff(mission_id, record_id, now=NOW + timedelta(hours=6))
    stale = cast("dict[str, Any]", later["handoff"])
    assert stale["ready"] is False
    assert stale["refresh"]["state"] == "needs_refresh"
    assert stale["refresh"]["can_claim_live"] is False
    assert "Check them at the shop before paying" in stale["refresh"]["sentence"]
    assert stale["refresh"]["price_age_minutes"] == 360
    assert any("Check them at the shop" in warning for warning in stale["warnings"])
    assert "cannot claim the price is live" in stale["notice"]


# --- AC-12: the exact variant link, or an honest limitation ------------------------------------


def test_ac_12_the_link_pins_the_variant_or_names_what_the_reader_must_still_choose() -> None:
    service, mission_id = researched(now=NOW)
    rows = service.evaluate(mission_id, now=NOW)
    assert rows
    disclosed = 0
    for row in rows:
        package = service.handoff(mission_id, row.record.record_id, now=NOW)
        link = cast("dict[str, Any]", cast("dict[str, Any]", package["handoff"])["link"])
        if link["exact"]:
            named = [str(value).lower() for value in link["variant"].values() if len(str(value)) >= 3]
            assert any(value in link["url"].lower() for value in named), (
                "an exact link's URL must actually carry the variant it claims to pin"
            )
            continue
        disclosed += 1
        assert link["note"], "an inexact link must say why it is inexact"
        for name, value in link["variant"].items():
            assert str(value) in link["note"], f"the note must name the {name} still to choose"
    assert disclosed, "the fixture shops do not namespace variants in their URLs, so this is the honest case"

    pinned = OfferRecord.model_validate(
        {
            "record_id": "shop-1",
            "source_id": "fixture-feed",
            "url": "https://shoes.example/p/walking-shoe?size=7&colour=black",
            "title": "Wide walking shoe",
            "price": Money(amount=Decimal("89.00"), currency="USD"),
            "observed_at": NOW - timedelta(minutes=10),
            "size": "7",
            "colour": "black",
        }
    )
    pinned_link = exact_variant_link(pinned)
    assert pinned_link.exact is True
    assert "already identifies this variant" in pinned_link.note
    assert pinned_link.url == pinned.url
