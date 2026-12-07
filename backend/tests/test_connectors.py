"""M2: the connector contract, the three fixture connectors, certification and the registry switch.

The fixtures are deliberately awkward (a repeated row, a scripted 503, a detail-only attribute) so
these tests exercise the parts of the contract that used to be discovered in production: silent
pagination truncation (D-01), a retry that is not idempotent, a burst answered when the manifest
promises a limit, and a connector that dedupes what it should have surfaced.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from shopping_agent.connectors.base import (
    CapabilityManifest,
    Connector,
    ConnectorCapabilityError,
    ConnectorDisabled,
    ConnectorError,
    ConnectorKind,
    OfferPage,
    RateLimited,
    SchemaDrift,
)
from shopping_agent.connectors.certify import certify, certify_all
from shopping_agent.connectors.fixture_api import ApiConnector
from shopping_agent.connectors.fixture_common import lead_days
from shopping_agent.connectors.fixture_feed import FeedConnector
from shopping_agent.connectors.fixture_page import PageConnector
from shopping_agent.connectors.live_stub import LiveStubConnector
from shopping_agent.connectors.registry import ConnectorRegistry, ConnectorState

QUERY = "wool coat women"
HANDLE_QUERY = "leather work handbag"


class FakeClock:
    """A monotonic clock that advances a second per read: normal pacing, no sleeping."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        self.now += 1.0
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FrozenClock:
    """A clock that does not move, so a burst is a burst and the throttle must refuse it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def test_every_fixture_satisfies_the_connector_protocol() -> None:
    for connector in (FeedConnector(), ApiConnector(), PageConnector()):
        assert isinstance(connector, Connector)
        manifest = connector.manifest
        assert manifest.kind in {ConnectorKind.FEED, ConnectorKind.API, ConnectorKind.PAGE}
        assert manifest.rights.register_id.startswith("RR-")
        for field in ("title", "price", "url"):
            assert manifest.supports(field), field


def test_feed_declares_every_field_it_can_supply_and_its_ceiling() -> None:
    manifest = FeedConnector().manifest
    assert manifest.missing_fields() == ()
    assert manifest.detail_supported is False
    assert manifest.pagination.reports_total is True


def test_page_manifest_says_which_fields_need_a_detail_read() -> None:
    manifest = PageConnector().manifest
    assert manifest.detail_supported is True
    assert set(manifest.fields_requiring_detail) <= set(manifest.fields_available)
    assert {"material", "returns"} <= set(manifest.fields_requiring_detail)


def test_api_manifest_promises_no_field_it_does_not_carry() -> None:
    manifest = ApiConnector().manifest
    assert "material" not in manifest.fields_available
    assert "material" in manifest.missing_fields()
    assert manifest.pagination.max_page_size == 4


def test_feed_walk_reads_every_declared_row_and_stops() -> None:
    feed = FeedConnector(clock=FakeClock())
    first = feed.search(QUERY)
    assert len(first.records) == 5
    assert first.declared_total == 6
    assert first.cursor is not None
    second = feed.search(QUERY, cursor=first.cursor)
    assert len(second.records) == 1
    assert second.cursor is None
    walked = [record.record_id for record in first.records + second.records]
    assert walked == ["fd-0001", "fd-0002", "fd-0003", "fd-0003", "fd-0004", "fd-0005"]


def test_feed_surfaces_a_repeated_row_instead_of_collapsing_it() -> None:
    feed = FeedConnector(clock=FakeClock())
    page = feed.search(QUERY)
    ids = [record.record_id for record in page.records]
    assert ids.count("fd-0003") == 2, "the capture lists the same row twice; dedupe happens in normalize"


def test_feed_keeps_a_blank_attribute_blank_rather_than_inventing_it() -> None:
    feed = FeedConnector(clock=FakeClock())
    records = feed.search(QUERY).records
    assert any(record.material is None for record in records)
    assert all(record.price.currency == "USD" for record in records)


def test_feed_cursor_from_another_query_is_refused() -> None:
    feed = FeedConnector(clock=FakeClock())
    with pytest.raises(SchemaDrift):
        feed.search(HANDLE_QUERY, cursor=f"{QUERY}:5")


def test_feed_has_no_detail_endpoint_and_says_so() -> None:
    with pytest.raises(ConnectorCapabilityError):
        FeedConnector(clock=FakeClock()).detail("fd-0001")


def test_feed_throttle_refuses_a_burst_and_then_allows_the_retry() -> None:
    clock = FrozenClock()
    feed = FeedConnector(clock=clock)
    feed.search(QUERY)
    with pytest.raises(RateLimited) as refused:
        feed.search(QUERY)
    assert 0 < refused.value.retry_after_ms <= feed.manifest.rate_limit.min_interval_ms
    clock.advance(feed.manifest.rate_limit.min_interval_ms / 1000)
    assert feed.search(QUERY).records


def test_api_pages_by_offset_and_reports_the_total() -> None:
    api = ApiConnector(clock=FakeClock())
    first = api.search(QUERY)
    assert len(first.records) == 2
    assert first.declared_total == 4
    second = api.search(QUERY, cursor=first.cursor or "")
    assert len(second.records) == 2
    assert second.cursor is None


def test_api_clamps_page_size_to_the_documented_cap() -> None:
    api = ApiConnector(clock=FakeClock())
    assert len(api.search(QUERY, page_size=50).records) <= 4


def test_api_transient_failure_is_survivable_and_the_retry_is_identical() -> None:
    api = ApiConnector(clock=FakeClock())
    cursor = str(api.manifest.pagination.page_size * 2)
    with pytest.raises(ConnectorError):
        api.search(QUERY, cursor=cursor)
    retry = api.search(QUERY, cursor=cursor)
    assert retry.records == ()
    assert retry.cursor is None


def test_api_normalises_its_own_shape_into_the_contract() -> None:
    api = ApiConnector(clock=FakeClock())
    record = api.search(QUERY).records[0]
    assert record.brand == "Beaumont"
    assert record.availability == "in_stock"
    assert isinstance(record.price.amount, Decimal)
    assert record.delivery_cost is not None


def test_a_lead_time_is_whole_days_or_a_drift_error() -> None:
    assert lead_days("3") == 3
    assert lead_days(4) == 4
    assert lead_days(None) is None
    for bad in ("2-4 days", "soon", 2.5, True, -1, 400):
        with pytest.raises(SchemaDrift):
            lead_days(bad)


def test_every_fixture_source_states_when_the_parcel_arrives() -> None:
    feed = {r.record_id: r.delivery_days for r in FeedConnector(clock=FakeClock()).search(QUERY).records}
    api = {r.record_id: r.delivery_days for r in ApiConnector(clock=FakeClock()).search(QUERY).records}
    page = {r.record_id: r.delivery_days for r in PageConnector(clock=FakeClock()).search(QUERY).records}

    assert feed["fd-0001"] == 4
    assert api["ap-9002"] == 3
    assert page["p-3001"] == 4, "a page's transit window is read at the last day it promises"
    assert page["p-3005"] is None, "a card that states no shipping window states nothing"
    assert not FeedConnector().manifest.supports("delivery_days"), (
        "a lead time is derived, so the connector contract is not widened by it"
    )


def test_api_prices_are_money_with_a_currency_code() -> None:
    for record in ApiConnector(clock=FakeClock()).search(QUERY).records:
        assert record.price.currency == "USD"
        assert record.price.amount == record.price.amount.quantize(Decimal("0.01"))

def test_page_listing_returns_one_record_per_card_including_the_duplicate_pair() -> None:
    page = PageConnector(clock=FakeClock())
    listing = page.search(QUERY)
    assert len(listing.records) == 5
    assert [r.record_id for r in listing.records][-2:] == ["p-3004", "p-3005"]
    assert listing.records[0].material is None, "composition only exists on the detail page"


def test_page_detail_reads_the_structured_data_and_the_chart() -> None:
    detail = PageConnector(clock=FakeClock()).detail("p-3001")
    assert detail.fields["material"] == "100% wool"
    assert detail.fields["colour"] == "Grey"
    assert detail.fields["returns"] == "30 days"
    assert detail.chart_image_url is not None
    assert detail.chart_image_url.endswith("chart-3001.svg")
    assert detail.observed_at.tzinfo is not None


def test_page_detail_for_a_slug_that_is_not_there_is_schema_drift() -> None:
    with pytest.raises(SchemaDrift):
        PageConnector(clock=FakeClock()).detail("p-9999")


def test_page_reads_the_second_capture_and_keeps_its_gtin() -> None:
    page = PageConnector(clock=FakeClock())
    listing = page.search(HANDLE_QUERY)
    assert listing.records
    first = listing.records[0]
    assert first.brand == "Aldergate"
    detail = page.detail(first.record_id)
    assert detail.fields["gtin"] == "00066677788899"
    assert detail.fields["material"] == "100% leather"


def test_page_holds_the_stricter_rate_limit_its_manifest_declares() -> None:
    clock = FrozenClock()
    page = PageConnector(clock=clock)
    page.search(QUERY)
    with pytest.raises(RateLimited):
        page.search(QUERY)


def test_registry_refuses_a_disabled_source_and_keeps_a_reason() -> None:
    registry = ConnectorRegistry()
    registry.register(FeedConnector(clock=FakeClock()))
    registry.disable("fixture-feed", "rights entry withdrawn")
    with pytest.raises(ConnectorDisabled):
        registry.get("fixture-feed")
    assert registry.status("fixture-feed").reason == "rights entry withdrawn"


def test_registry_degrade_keeps_the_source_answering_but_out_of_healthy() -> None:
    registry = ConnectorRegistry()
    registry.register(FeedConnector(clock=FakeClock()))
    registry.degrade("fixture-feed", "error rate 12%")
    assert registry.get("fixture-feed").manifest.source_id == "fixture-feed"
    assert registry.healthy() == []
    assert registry.status("fixture-feed").state is ConnectorState.DEGRADED
    registry.enable("fixture-feed")
    assert registry.healthy() == ["fixture-feed"]


def test_registry_refuses_a_second_connector_with_the_same_source_id() -> None:
    registry = ConnectorRegistry()
    registry.register(ApiConnector(clock=FakeClock()))
    with pytest.raises(ValueError):
        registry.register(ApiConnector(clock=FakeClock()))


def test_live_stub_is_listed_and_refuses_until_credentials_and_rights_exist() -> None:
    stub = LiveStubConnector()
    with pytest.raises(ConnectorDisabled) as refused:
        stub.search(QUERY)
    assert "rights-register entry" in str(refused.value)
    with pytest.raises(ConnectorDisabled):
        stub.detail("anything")


@pytest.mark.parametrize("kind", [FeedConnector, ApiConnector, PageConnector])
def test_certification_passes_every_check_for_each_fixture(kind: type[Connector]) -> None:
    report = certify(kind(), factory=lambda: kind())
    assert report.passed, report.as_text()
    assert {check.name for check in report.checks} == {
        "manifest",
        "schema",
        "pagination",
        "retry",
        "rate_limit",
        "freshness",
        "duplicates",
    }
    assert "RESULT: PASS" in report.as_text()


def test_certification_catches_silent_truncation_instead_of_passing_it() -> None:
    class Truncating(FeedConnector):
        def search(self, query: str, *, cursor: str | None = None, page_size: int | None = None) -> OfferPage:
            page = super().search(query, cursor=cursor, page_size=page_size)
            return page.model_copy(update={"records": page.records[: max(1, len(page.records) - 1)]})

    report = certify(Truncating(clock=FakeClock()), factory=lambda: Truncating(clock=FakeClock()))
    assert report.passed is False
    pagination = next(check for check in report.checks if check.name == "pagination")
    assert pagination.passed is False
    assert "truncation" in pagination.detail
    assert "RESULT: FAIL" in report.as_text()


def test_certification_reports_a_check_it_could_not_prove_rather_than_guessing() -> None:
    report = certify(FeedConnector(clock=FakeClock()))
    unproven = {check.name: check for check in report.checks if not check.passed}
    assert set(unproven) == {"retry", "rate_limit"}
    assert all("no factory" in check.detail for check in unproven.values())


def test_certify_all_returns_one_report_per_connector() -> None:
    reports = certify_all(
        [FeedConnector(clock=FakeClock()), ApiConnector(clock=FakeClock()), PageConnector(clock=FakeClock())]
    )
    assert [report.source_id for report in reports] == ["fixture-feed", "fixture-api", "fixture-page"]
    assert all(report.passed for report in reports)


def test_certification_freshness_uses_the_manifest_ttl_not_the_capture_date() -> None:
    stale = datetime(2020, 1, 1, tzinfo=UTC)
    report = certify(
        FeedConnector(clock=FakeClock(), replay_at=stale),
        factory=lambda: FeedConnector(clock=FakeClock(), replay_at=stale),
    )
    freshness = next(check for check in report.checks if check.name == "freshness")
    assert freshness.passed is False
    assert "TTL" in freshness.detail


def test_records_are_typed_end_to_end_not_dictionaries() -> None:
    record = FeedConnector(clock=FakeClock()).search(QUERY).records[0]
    assert record.source_id == "fixture-feed"
    assert record.identity_keys()[0].startswith("gtin:")
    assert isinstance(record.observed_at, datetime)


def test_a_manifest_without_title_price_and_url_is_refused() -> None:
    with pytest.raises(ValueError):
        CapabilityManifest(
            source_id="broken",
            name="Broken",
            kind=ConnectorKind.FEED,
            fields_available=("brand",),
            pagination=FeedConnector(clock=FakeClock()).manifest.pagination,
            rate_limit=FeedConnector(clock=FakeClock()).manifest.rate_limit,
            freshness=FeedConnector(clock=FakeClock()).manifest.freshness,
            rights=FeedConnector(clock=FakeClock()).manifest.rights,
        )
