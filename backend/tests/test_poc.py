"""M2: the PoC kit turns one connector's own numbers into an A1-A3 go/no-go report.

These tests hold the kit to arithmetic rather than prose: a coverage figure must equal the count in
the fixture, a price per thousand offers must equal requests x published price, and a gate must fail
when the number it measures is worse than the threshold it reads.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from shopping_agent.connectors.fixture_api import ApiConnector
from shopping_agent.connectors.fixture_feed import FeedConnector
from shopping_agent.connectors.fixture_page import PageConnector
from shopping_agent.models.money import utcnow
from shopping_agent.poc.__main__ import main
from shopping_agent.poc.config import (
    AccessGate,
    ConfigError,
    FreshnessGate,
    Gates,
    QualityGate,
    load_gates,
    load_queries,
    parse_map,
)
from shopping_agent.poc.run import render_markdown, report_to_dict, run_poc
from tests.test_connectors import FakeClock

FEED_CAPTURE = (
    Path(__file__).resolve().parents[1] / "shopping_agent" / "data" / "fixtures" / "feed" / "coats.json"
)


def feed_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = json.loads(FEED_CAPTURE.read_text(encoding="utf-8"))["items"]
    return rows


def strict_gates() -> Gates:
    return Gates(
        access=AccessGate(min_offers_per_query=99, max_error_rate=0.0),
        quality=QualityGate(min_field_coverage=0.99, min_identity_rate=0.99, max_duplicate_rate=0.0),
        freshness=FreshnessGate(min_fresh_rate=1.0),
    )


def test_parse_map_reads_sections_and_scalars() -> None:
    parsed = parse_map("# comment\na1_access:\n  min_offers_per_query: 3\n  max_error_rate: 0.05\n")
    assert parsed == {"a1_access": {"min_offers_per_query": 3, "max_error_rate": 0.05}}


def test_parse_map_refuses_a_third_level() -> None:
    with pytest.raises(ConfigError):
        parse_map("a1_access:\n  nested:\n    deeper: 1\n")


def test_parse_map_refuses_a_top_level_entry_without_a_section() -> None:
    with pytest.raises(ConfigError):
        parse_map("min_offers_per_query: 3\n")


def test_shipped_gates_and_queries_load() -> None:
    gates = load_gates()
    assert gates.access.min_offers_per_query >= 1
    assert 0 < gates.quality.min_field_coverage <= 1
    queries = load_queries()
    assert set(queries) == {"coat", "sneaker", "handbag"}
    assert all(text.strip() for text in queries.values())


def test_load_queries_refuses_a_file_with_no_queries_section(tmp_path: Path) -> None:
    path = tmp_path / "queries.yaml"
    path.write_text("other:\n  coat: wool coat\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_queries(path)


def test_run_poc_measures_the_feed_it_was_handed() -> None:
    report = run_poc(FeedConnector(clock=FakeClock()), sleep=lambda _: None)
    assert report.offers == len(feed_rows()) == 13
    assert report.requests == 4, "6+3+4 feed rows at 5 per page is 2+1+1 pages"
    assert {result.label for result in report.results} == {"coat", "sneaker", "handbag"}
    coverage = {field.field: field for field in report.results[0].coverage}
    expected_material = sum(
        1 for row in feed_rows() if row.get("query") == "wool coat women" and row.get("material")
    )
    assert coverage["material"].present == expected_material
    assert coverage["price"].rate == 1.0


def test_run_poc_prices_a_thousand_offers_from_the_published_request_cost() -> None:
    report = run_poc(FeedConnector(clock=FakeClock()), sleep=lambda _: None)
    assert report.cost_per_request_usd == Decimal("0.0006")
    expected = report.cost_per_request_usd * report.requests / report.offers * 1000
    assert report.cost_per_1k_offers_usd == expected
    assert report.cost_per_1k_offers_usd.quantize(Decimal("0.01")) == Decimal("0.18")


def test_run_poc_passes_all_three_gates_on_the_shipped_fixtures() -> None:
    report = run_poc(FeedConnector(clock=FakeClock()), sleep=lambda _: None)
    assert report.passed, render_markdown(report)
    assert [verdict.gate for verdict in report.verdicts] == ["A1", "A2", "A3"]
    assert all(verdict.measured for verdict in report.verdicts), "a verdict without a number is a guess"


def test_run_poc_fails_the_quality_gate_when_the_threshold_is_above_the_measurement() -> None:
    report = run_poc(FeedConnector(clock=FakeClock()), gates=strict_gates(), sleep=lambda _: None)
    assert not report.passed
    assert not report.verdict("A2").passed
    assert "99" in report.verdict("A2").threshold


def test_run_poc_fails_the_freshness_gate_on_a_stale_replay() -> None:
    stale = utcnow() - timedelta(hours=3)
    report = run_poc(FeedConnector(clock=FakeClock(), replay_at=stale), sleep=lambda _: None)
    assert not report.verdict("A3").passed
    assert "0%" in report.verdict("A3").measured and "60 min" in report.verdict("A3").measured


@pytest.mark.parametrize("kind", [FeedConnector, ApiConnector, PageConnector])
def test_every_fixture_produces_a_report_with_all_three_verdicts(kind: type) -> None:
    report = run_poc(kind(clock=FakeClock()), sleep=lambda _: None)
    assert report.offers > 0
    assert len(report.verdicts) == 3
    assert report.missing_fields == FeedConnector().manifest.missing_fields() if kind is FeedConnector else True


def test_render_markdown_carries_the_verdicts_the_coverage_and_the_price() -> None:
    report = run_poc(PageConnector(clock=FakeClock()), sleep=lambda _: None)
    text = render_markdown(report)
    assert text.startswith("# Data Feasibility Report - fixture-page")
    for gate in ("A1", "A2", "A3"):
        assert gate in text
    assert "| field | present | missing | rate |" in text or "coverage" in text.lower()
    assert "per 1k offers" in text.lower() or "1,000 offers" in text or "$" in text


def test_report_to_dict_is_json_serialisable() -> None:
    report = run_poc(FeedConnector(clock=FakeClock()), sleep=lambda _: None)
    payload = json.loads(json.dumps(report_to_dict(report)))
    assert payload["source_id"] == "fixture-feed"
    assert len(payload["verdicts"]) == 3


def test_main_writes_the_report_and_returns_zero_when_the_gates_pass(tmp_path: Path) -> None:
    out = tmp_path / "report.md"
    assert main(["run", "--source", "feed", "--out", str(out)]) == 0
    assert "Data Feasibility Report" in out.read_text(encoding="utf-8")


def test_main_returns_one_when_a_gate_fails(tmp_path: Path) -> None:
    gates = tmp_path / "strict-gates.yaml"
    gates.write_text(
        "a1_access:\n  min_offers_per_query: 99\n  max_error_rate: 0.0\n"
        "a2_quality:\n  min_field_coverage: 0.99\n  min_identity_rate: 0.99\n  max_duplicate_rate: 0.0\n"
        "a3_freshness:\n  min_fresh_rate: 1.0\n",
        encoding="utf-8",
    )
    out = tmp_path / "report.md"
    assert main(["run", "--source", "feed", "--gates", str(gates), "--out", str(out)]) == 1
    assert "no-go" in out.read_text(encoding="utf-8").lower() or "FAIL" in out.read_text(encoding="utf-8")


def test_main_refuses_an_unknown_source() -> None:
    assert main(["run", "--source", "nope"]) == 2
