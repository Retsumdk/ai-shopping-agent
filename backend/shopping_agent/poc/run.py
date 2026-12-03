"""Measure a source the way Phase A asks (DOC-06 A1-A3) and print the verdicts, not an opinion.

Nothing here decides whether a retailer is *worth* onboarding. It measures what the source actually
returned on a short query list - how many offers, which DOC-03 fields arrived, how often identity is
present, how many rows repeat, how fresh the observation is, what the requests cost - and compares
each number with ``gates.yaml``. A FAIL names the measured value and the threshold beside it, so the
conversation with a vendor starts from a number.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from shopping_agent.connectors.base import (
    REQUIRED_FIELDS,
    Connector,
    ConnectorError,
    ConnectorUnavailable,
    OfferRecord,
    RateLimited,
)
from shopping_agent.models.money import utcnow

from .config import Gates, load_gates, load_queries

MAX_RETRIES = 6


@dataclass(frozen=True)
class FieldCoverage:
    """How often one DOC-03 field arrived with a value, and what a missing value costs."""

    field: str
    present: int
    total: int

    @property
    def rate(self) -> float:
        return self.present / self.total if self.total else 0.0


@dataclass(frozen=True)
class QueryResult:
    label: str
    query: str
    offers: int
    pages: int
    requests: int
    retries: int
    errors: int
    duplicates: int
    identity_rate: float
    fresh_rate: float
    worst_age_minutes: float
    coverage: tuple[FieldCoverage, ...]

    @property
    def field_coverage(self) -> float:
        if not self.coverage:
            return 0.0
        return sum(c.present for c in self.coverage) / sum(c.total for c in self.coverage)


@dataclass(frozen=True)
class GateVerdict:
    gate: str
    name: str
    passed: bool
    measured: str
    threshold: str
    detail: str


@dataclass(frozen=True)
class FeasibilityReport:
    source_id: str
    kind: str
    generated_at: Any
    results: tuple[QueryResult, ...]
    verdicts: tuple[GateVerdict, ...]
    cost_per_request_usd: Decimal
    missing_fields: tuple[str, ...]
    caveats: tuple[str, ...] = field(default=())

    @property
    def passed(self) -> bool:
        return all(verdict.passed for verdict in self.verdicts)

    @property
    def offers(self) -> int:
        return sum(result.offers for result in self.results)

    @property
    def requests(self) -> int:
        return sum(result.requests for result in self.results)

    @property
    def cost_usd(self) -> Decimal:
        return self.cost_per_request_usd * Decimal(self.requests)

    @property
    def cost_per_1k_offers_usd(self) -> Decimal:
        if not self.offers:
            return Decimal("0")
        return self.cost_usd / Decimal(self.offers) * Decimal(1000)

    def verdict(self, gate: str) -> GateVerdict:
        for verdict in self.verdicts:
            if verdict.gate == gate:
                return verdict
        raise KeyError(gate)


def _field_value(record: OfferRecord, name: str) -> object | None:
    return getattr(record, name, None)


def _walk(
    connector: Connector,
    query: str,
    *,
    sleep: Callable[[float], None],
) -> tuple[list[OfferRecord], int, int, int]:
    """Read every page of one query, backing off when the source says so."""
    records: list[OfferRecord] = []
    cursor: str | None = None
    pages = 0
    retries = 0
    errors = 0
    size = connector.manifest.pagination.page_size
    while True:
        attempts = 0
        while True:
            try:
                page = connector.search(query, cursor=cursor, page_size=size)
                break
            except RateLimited as exc:
                retries += 1
                if retries > MAX_RETRIES:
                    errors += 1
                    return records, pages, retries, errors
                sleep(exc.retry_after_ms / 1000)
            except ConnectorUnavailable:
                attempts += 1
                retries += 1
                if attempts > 1:
                    errors += 1
                    return records, pages, retries, errors
                sleep(0.05)
            except ConnectorError:
                errors += 1
                return records, pages, retries, errors
        pages += 1
        records.extend(page.records)
        if page.cursor is None:
            return records, pages, retries, errors
        cursor = page.cursor


def _measure(label: str, query: str, records: Sequence[OfferRecord], pages: int, retries: int,
             errors: int, requests: int, connector: Connector) -> QueryResult:
    total = len(records)
    coverage = tuple(
        FieldCoverage(name, sum(1 for r in records if _field_value(r, name) is not None), total)
        for name in REQUIRED_FIELDS
    )
    identities: set[str] = set()
    duplicates = 0
    for record in records:
        keys = record.identity_keys()
        if not keys:
            continue
        if any(key in identities for key in keys):
            duplicates += 1
        identities.update(keys)
    gtin_present = sum(1 for r in records if r.gtin)
    ttl = connector.manifest.freshness.critical_ttl_minutes
    now = utcnow()
    ages = [(now - record.observed_at).total_seconds() / 60 for record in records]
    fresh = sum(1 for age in ages if age <= ttl)
    return QueryResult(
        label=label,
        query=query,
        offers=total,
        pages=pages,
        requests=requests,
        retries=retries,
        errors=errors,
        duplicates=duplicates,
        identity_rate=gtin_present / total if total else 0.0,
        fresh_rate=fresh / total if total else 0.0,
        worst_age_minutes=max(ages) if ages else 0.0,
        coverage=coverage,
    )


def _verdicts(results: Sequence[QueryResult], connector: Connector, gates: Gates) -> tuple[GateVerdict, ...]:
    ttl = connector.manifest.freshness.critical_ttl_minutes
    offers = sum(r.offers for r in results)
    requests = sum(r.requests for r in results)
    errors = sum(r.errors for r in results)
    thin = [r.label for r in results if r.offers < gates.access.min_offers_per_query]
    error_rate = errors / requests if requests else 1.0
    access_ok = not thin and error_rate <= gates.access.max_error_rate
    access_detail = (
        "every query returned at least the minimum"
        if not thin
        else f"thin or empty: {', '.join(thin)}"
    )
    verdicts = [
        GateVerdict(
            "A1",
            "access",
            access_ok,
            f"min {min((r.offers for r in results), default=0)} offers/query, error rate {error_rate:.1%}",
            f"min {gates.access.min_offers_per_query} offers/query, "
            f"error rate <= {gates.access.max_error_rate:.0%}",
            access_detail,
        )
    ]
    coverage = sum(r.offers * r.field_coverage for r in results) / offers if offers else 0.0
    identity = sum(r.offers * r.identity_rate for r in results) / offers if offers else 0.0
    duplicate_rate = sum(r.duplicates for r in results) / offers if offers else 0.0
    quality_ok = (
        coverage >= gates.quality.min_field_coverage
        and identity >= gates.quality.min_identity_rate
        and duplicate_rate <= gates.quality.max_duplicate_rate
    )
    verdicts.append(
        GateVerdict(
            "A2",
            "quality",
            quality_ok,
            f"field coverage {coverage:.0%}, identity {identity:.0%}, duplicates {duplicate_rate:.0%}",
            f"coverage >= {gates.quality.min_field_coverage:.0%}, "
            f"identity >= {gates.quality.min_identity_rate:.0%}, "
            f"duplicates <= {gates.quality.max_duplicate_rate:.0%}",
            f"{len(connector.manifest.missing_fields())} required field(s) the source cannot supply at all",
        )
    )
    fresh_rate = sum(r.offers * r.fresh_rate for r in results) / offers if offers else 0.0
    verdicts.append(
        GateVerdict(
            "A3",
            "freshness",
            fresh_rate >= gates.freshness.min_fresh_rate,
            f"{fresh_rate:.0%} of observations within {ttl} min",
            f">= {gates.freshness.min_fresh_rate:.0%} within {ttl} min",
            "age is measured from each record's own observed_at",
        )
    )
    return tuple(verdicts)


def run_poc(
    connector: Connector,
    *,
    queries: Mapping[str, str] | None = None,
    gates: Gates | None = None,
    sleep: Callable[[float], None] = time.sleep,
    caveats: Sequence[str] = (),
) -> FeasibilityReport:
    """Walk every query against one connector and grade A1-A3 from the numbers it returned."""
    query_list = dict(queries) if queries is not None else load_queries()
    gate_set = gates if gates is not None else load_gates()
    if not query_list:
        raise ValueError("a feasibility run needs at least one query")
    results: list[QueryResult] = []
    try:
        for label, text in query_list.items():
            before = getattr(connector, "requests", 0)
            records, pages, retries, errors = _walk(connector, text, sleep=sleep)
            used = getattr(connector, "requests", 0) - (before if isinstance(before, int) else 0)
            results.append(
                _measure(label, text, records, pages, retries, errors, int(used), connector)
            )
    finally:
        connector.close()
    manifest = connector.manifest
    return FeasibilityReport(
        source_id=manifest.source_id,
        kind=str(manifest.kind),
        generated_at=utcnow(),
        results=tuple(results),
        verdicts=_verdicts(results, connector, gate_set),
        cost_per_request_usd=manifest.cost_per_request_usd,
        missing_fields=manifest.missing_fields(),
        caveats=tuple(caveats),
    )


def render_markdown(report: FeasibilityReport, *, queries: Mapping[str, str] | None = None) -> str:
    """The Data Feasibility Report, in the order a reader asks the questions."""
    lines = [
        f"# Data Feasibility Report - {report.source_id}",
        "",
        f"Source kind: `{report.kind}` · generated {report.generated_at:%Y-%m-%d %H:%M} UTC · "
        f"{report.offers} offers over {report.requests} request(s)",
        "",
        "## Verdict",
        "",
        "| Gate | Question | Result | Measured | Threshold |",
        "| --- | --- | --- | --- | --- |",
    ]
    for verdict in report.verdicts:
        lines.append(
            f"| {verdict.gate} | {verdict.name} | {'PASS' if verdict.passed else 'FAIL'} | "
            f"{verdict.measured} | {verdict.threshold} |"
        )
    lines += ["", f"Overall: **{'PASS' if report.passed else 'FAIL'}**", ""]
    lines += [
        "## Per query",
        "",
        "| Row | Query | Offers | Pages | Requests | Retries | Errors | Duplicates | Identity | Fresh |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for result in report.results:
        lines.append(
            f"| {result.label} | {result.query} | {result.offers} | {result.pages} | {result.requests} | "
            f"{result.retries} | {result.errors} | {result.duplicates} | {result.identity_rate:.0%} | "
            f"{result.fresh_rate:.0%} |"
        )
    lines += ["", "## Field coverage (DOC-03 required fields)", ""]
    labels = [r.label for r in report.results]
    header = "| Field | " + " | ".join(labels) + " | Worst |"
    lines += [header, "| --- | " + " | ".join("---" for _ in labels) + " | --- |"]
    for index, name in enumerate(REQUIRED_FIELDS):
        cells = []
        rates = []
        for result in report.results:
            coverage = result.coverage[index]
            cells.append(f"{coverage.present}/{coverage.total}")
            rates.append(coverage.rate)
        worst = min(rates) if rates else 0.0
        lines.append(f"| {name} | " + " | ".join(cells) + f" | {worst:.0%} |")
    if report.missing_fields:
        lines += ["", f"Not supplied by this source at all: {', '.join(report.missing_fields)}."]
    lines += [
        "",
        "## Cost",
        "",
        f"- measured: {report.requests} request(s) for {report.offers} offer(s) = "
        f"${report.cost_usd:.4f} at ${report.cost_per_request_usd:.4f}/request",
        f"- per 1,000 offers: **${report.cost_per_1k_offers_usd:.2f}** (this source's own request price; "
        "call it a lower bound until page and image fetches are included)",
    ]
    if report.caveats:
        lines += ["", "## Limits of this run", ""]
        lines += [f"- {caveat}" for caveat in report.caveats]
    lines += ["", "## Exact commands (so they can be re-run and fail loudly)", ""]
    lines += [
        "```",
        "python -m shopping_agent.poc run --source " + report.source_id + " --out feasibility.md",
        "```",
        "",
        "Thresholds live in `shopping_agent/poc/gates.yaml`. The verdicts above are measured against "
        "that file, not against an opinion: change a number there and re-run.",
        "",
    ]
    return "\n".join(lines)


__all__ = [
    "FeasibilityReport",
    "FieldCoverage",
    "GateVerdict",
    "QueryResult",
    "render_markdown",
    "run_poc",
]


def report_to_dict(report: FeasibilityReport) -> dict[str, Any]:
    """The same report as data, for a caller that wants to graph it rather than read it."""
    return {
        "source_id": report.source_id,
        "kind": report.kind,
        "generated_at": report.generated_at.isoformat(),
        "passed": report.passed,
        "offers": report.offers,
        "requests": report.requests,
        "cost_usd": str(report.cost_usd),
        "cost_per_1k_offers_usd": str(report.cost_per_1k_offers_usd),
        "missing_fields": list(report.missing_fields),
        "verdicts": [
            {
                "gate": v.gate,
                "name": v.name,
                "passed": v.passed,
                "measured": v.measured,
                "threshold": v.threshold,
                "detail": v.detail,
            }
            for v in report.verdicts
        ],
        "queries": [
            {
                "label": r.label,
                "query": r.query,
                "offers": r.offers,
                "pages": r.pages,
                "requests": r.requests,
                "retries": r.retries,
                "errors": r.errors,
                "duplicates": r.duplicates,
                "identity_rate": r.identity_rate,
                "fresh_rate": r.fresh_rate,
                "field_coverage": {c.field: c.rate for c in r.coverage},
            }
            for r in report.results
        ],
    }
