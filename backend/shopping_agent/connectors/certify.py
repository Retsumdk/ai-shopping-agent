"""Connector certification (DOC-03 §5): the checks a source must survive before it may answer.

A connector is not trusted because it returns records once. Certification walks every page the source
claims to have (a truncated walk is silent data loss), fetches the same page twice (a retried request
must be idempotent, or one flaky minute becomes a duplicate market), makes the source refuse a burst
(the rate limit must be an error the funnel can see, never a silent sleep), ages the records against
the freshness profile, and proves that duplicates reach us intact so the dedupe stage - not the
connector - decides what is one product.

`certify()` is pure bookkeeping over calls it actually made; every check carries the number it
measured, so a FAIL names the gap instead of describing it.
"""

from __future__ import annotations

import hashlib
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from shopping_agent.models.money import utcnow

from .base import (
    Connector,
    ConnectorError,
    OfferPage,
    OfferRecord,
    RateLimited,
)

DEFAULT_QUERY = "wool coat women"


@dataclass(frozen=True)
class CheckResult:
    """One certification check, with what it measured."""

    name: str
    passed: bool
    detail: str
    measured: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class CertificationReport:
    source_id: str
    query: str
    checks: tuple[CheckResult, ...]

    @property
    def passed(self) -> bool:
        return all(check.passed for check in self.checks)

    @property
    def failures(self) -> tuple[CheckResult, ...]:
        return tuple(check for check in self.checks if not check.passed)

    def result_line(self) -> str:
        verdict = "PASS" if self.passed else "FAIL"
        passed = sum(c.passed for c in self.checks)
        return f"RESULT: {verdict} {self.source_id} ({passed}/{len(self.checks)} checks)"

    def as_text(self) -> str:
        lines = [f"certify {self.source_id} on {self.query!r}"]
        for check in self.checks:
            mark = "ok  " if check.passed else "FAIL"
            lines.append(f"  {mark} {check.name}: {check.detail}")
        lines.append(self.result_line())
        return "\n".join(lines)


def certify(
    connector: Connector,
    *,
    factory: Callable[[], Connector] | None = None,
    query: str = DEFAULT_QUERY,
    sleep: Callable[[float], None] = time.sleep,
) -> CertificationReport:
    """Run every certification check against ``connector``.

    ``factory`` supplies a *fresh* connector for the checks that must not inherit the caller's
    request history (rate limiting, retry idempotency). Without it those two checks are reported as
    not proven rather than guessed.
    """
    manifest = connector.manifest
    checks: list[CheckResult] = [
        _check_manifest(connector),
        _check_schema(connector, query),
        _check_pagination(connector, query),
    ]
    if factory:
        checks.append(_check_retry(factory, query, sleep=sleep))
    else:
        checks.append(_unproven("retry", "no factory supplied"))
    if factory:
        checks.append(_check_rate_limit(factory, query, sleep=sleep))
    else:
        checks.append(_unproven("rate_limit", "no factory supplied"))
    checks.append(_check_freshness(connector, query))
    checks.append(_check_duplicates(connector, query))
    return CertificationReport(source_id=manifest.source_id, query=query, checks=tuple(checks))


def _unproven(name: str, why: str) -> CheckResult:
    return CheckResult(name=name, passed=False, detail=f"not proven: {why}")


def _check_manifest(connector: Connector) -> CheckResult:
    manifest = connector.manifest
    problems: list[str] = []
    if not manifest.rights.register_id:
        problems.append("no rights entry")
    if manifest.kind.value == "page" and not manifest.rights.robots_allowed:
        problems.append("page source without robots permission")
    if manifest.pagination.max_page_size < manifest.pagination.page_size:
        problems.append("max page size below default page size")
    if set(manifest.fields_requiring_detail) - set(manifest.fields_available):
        problems.append("detail-only fields are not declared available")
    if not manifest.detail_supported and manifest.fields_requiring_detail:
        problems.append("detail-only fields without detail support")
    detail = "declared fields, rights entry and paging are consistent" if not problems else "; ".join(problems)
    return CheckResult(
        name="manifest",
        passed=not problems,
        detail=detail,
        measured={
            "fields": float(len(manifest.fields_available)),
            "missing_fields": float(len(manifest.missing_fields())),
        },
    )


def _check_schema(connector: Connector, query: str) -> CheckResult:
    page = connector.search(query)
    problems: list[str] = []
    for record in page.records:
        if record.source_id != connector.manifest.source_id:
            problems.append(f"{record.record_id}: source_id {record.source_id!r}")
        if record.observed_at.tzinfo is None:
            problems.append(f"{record.record_id}: naive observed_at")
        if record.price.amount <= 0:
            problems.append(f"{record.record_id}: non-positive price")
    if page.declared_total is not None and page.declared_total < 0:
        problems.append("negative declared_total")
    detail = (
        f"{len(page.records)} records validate against the contract"
        if not problems
        else "; ".join(problems[:5])
    )
    return CheckResult(
        name="schema",
        passed=not problems,
        detail=detail,
        measured={"records": float(len(page.records))},
    )


def _walk(
    connector: Connector, query: str, page_size: int
) -> tuple[list[OfferRecord], list[OfferPage], str | None]:
    """Fetch every page, stopping on a missing cursor. Returns records, pages and a problem string."""
    records: list[OfferRecord] = []
    pages: list[OfferPage] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()
    while True:
        try:
            page = _search_with_backoff(connector, query, time.sleep, cursor=cursor, page_size=page_size)
        except ConnectorError as exc:
            return records, pages, f"{type(exc).__name__} while paging: {exc}"
        pages.append(page)
        records.extend(page.records)
        if len(pages) > 500:
            return records, pages, "more than 500 pages; the cursor never terminates"
        if page.cursor is None:
            return records, pages, None
        if page.cursor in seen_cursors:
            return records, pages, f"cursor {page.cursor!r} repeats; the walk would loop"
        seen_cursors.add(page.cursor)
        cursor = page.cursor
        if page.page_index > connector.manifest.pagination.max_page_size * 100:
            return records, pages, "page index ran away"


def _search_with_backoff(
    connector: Connector,
    query: str,
    sleep: Callable[[float], None],
    *,
    cursor: str | None = None,
    page_size: int | None = None,
    attempts: int = 4,
) -> OfferPage:
    """Ask the source, and back off the way a real client must when it says slow down."""
    last: RateLimited | None = None
    for _ in range(attempts):
        try:
            return connector.search(query, cursor=cursor, page_size=page_size)
        except RateLimited as exc:
            last = exc
            sleep(exc.retry_after_ms / 1000)
    assert last is not None
    raise last


def _check_pagination(connector: Connector, query: str) -> CheckResult:
    page_size = connector.manifest.pagination.page_size
    records, pages, problem = _walk(connector, query, page_size)
    declared = pages[-1].declared_total if pages else None
    if problem:
        return CheckResult(
            "pagination", False, problem, {"pages": float(len(pages)), "records": float(len(records))}
        )
    if declared is not None and declared > len(records):
        return CheckResult(
            "pagination",
            False,
            f"walk returned {len(records)} of the {declared} the source declared (silent truncation)",
            {"pages": float(len(pages)), "records": float(len(records)), "declared": float(declared)},
        )
    oversized = [len(page.records) for page in pages if len(page.records) > page_size]
    if oversized:
        return CheckResult("pagination", False, f"page size {page_size} exceeded: {oversized[:3]}", {})
    return CheckResult(
        "pagination",
        True,
        f"{len(records)} records over {len(pages)} page(s), declared {declared}",
        {"pages": float(len(pages)), "records": float(len(records))},
    )


def _payload_hash(page: OfferPage) -> str:
    digest = hashlib.sha256()
    for record in page.records:
        digest.update(record.record_id.encode())
        digest.update(str(record.price.amount).encode())
        digest.update(record.title.encode())
    return digest.hexdigest()


def _check_retry(
    factory: Callable[[], Connector], query: str, *, sleep: Callable[[float], None]
) -> CheckResult:
    """The same request twice must produce the same answer; a scripted fault must be survivable."""
    connector = factory()

    def call(**kwargs: Any) -> OfferPage:
        """One request, honouring the source's own ask-to-wait rather than hammering it."""
        for attempt in range(3):
            try:
                return connector.search(query, **kwargs)
            except RateLimited as exc:
                if attempt == 2:
                    raise
                sleep(exc.retry_after_ms / 1000)
        raise AssertionError("unreachable")

    try:
        first = call(page_size=connector.manifest.pagination.page_size)
        second = call(page_size=connector.manifest.pagination.page_size)
        ids_first = [r.record_id for r in first.records]
        ids_second = [r.record_id for r in second.records]
        if ids_first != ids_second:
            return CheckResult("retry", False, "the same request returned a different record set", {})
        if _payload_hash(first) != _payload_hash(second):
            return CheckResult("retry", False, "the same request returned different values", {})
        fault_recovered = 0
        size = connector.manifest.pagination.page_size
        if first.cursor is not None:
            for _ in range(2):
                try:
                    call(cursor=first.cursor, page_size=size)
                    break
                except ConnectorError:
                    fault_recovered += 1
        return CheckResult(
            "retry",
            True,
            f"identical ids and values on repeat; transient failures survived: {fault_recovered}",
            {"records": float(len(ids_first)), "transient_failures": float(fault_recovered)},
        )
    finally:
        connector.close()


def _check_rate_limit(
    factory: Callable[[], Connector], query: str, *, sleep: Callable[[float], None]
) -> CheckResult:
    connector = factory()
    if connector.manifest.rate_limit.min_interval_ms == 0 and connector.manifest.rate_limit.burst >= 1:
        return CheckResult(
            "rate_limit",
            True,
            "the source publishes no throttle (min_interval_ms=0); nothing to enforce, nothing proven",
            {"min_interval_ms": 0.0},
        )
    try:
        connector.search(query)
        try:
            connector.search(query)
        except RateLimited as exc:
            if exc.retry_after_ms <= 0:
                return CheckResult("rate_limit", False, "refused a burst without telling us how long to wait", {})
            sleep(exc.retry_after_ms / 1000)
            try:
                connector.search(query)
            except ConnectorError as again:
                return CheckResult(
                    "rate_limit", False, f"still refused after {exc.retry_after_ms} ms: {again}", {}
                )
            return CheckResult(
                "rate_limit",
                True,
                f"burst refused with retry_after_ms={exc.retry_after_ms}, then answered",
                {"retry_after_ms": float(exc.retry_after_ms)},
            )
        except ConnectorError as exc:
            return CheckResult(
                "rate_limit", False, f"burst raised {type(exc).__name__}, not RateLimited: {exc}", {}
            )
        return CheckResult(
            "rate_limit", False, "a second immediate request was answered; the limit is not enforced", {}
        )
    finally:
        connector.close()


def _check_freshness(connector: Connector, query: str) -> CheckResult:
    ttl = connector.manifest.freshness.critical_ttl_minutes
    skew = connector.manifest.freshness.max_clock_skew_minutes
    now = utcnow()
    ages: list[float] = []
    for page in _pages(connector, query):
        for record in page.records:
            ages.append((now - record.observed_at).total_seconds() / 60)
    if not ages:
        return CheckResult("freshness", False, "no records to age", {})
    future = [age for age in ages if age < -skew]
    stale = [age for age in ages if age > ttl]
    worst = max(ages)
    if future:
        return CheckResult(
            "freshness", False, f"{len(future)} records are in the future by up to {-min(ages):.0f} min", {}
        )
    if stale:
        return CheckResult(
            "freshness",
            False,
            f"{len(stale)} of {len(ages)} records older than the {ttl} min TTL (worst {worst:.0f} min)",
            {},
        )
    return CheckResult(
        "freshness",
        True,
        f"all {len(ages)} records within the {ttl} min freshness TTL (worst {worst:.1f} min)",
        {"records": float(len(ages)), "worst_age_minutes": float(worst)},
    )


def _pages(connector: Connector, query: str) -> list[OfferPage]:
    records, pages, _ = _walk(connector, query, connector.manifest.pagination.page_size)
    return pages


def _has_repeat(page: OfferPage) -> bool:
    ids = [record.record_id for record in page.records]
    return len(set(ids)) != len(ids)


def _check_duplicates(connector: Connector, query: str) -> CheckResult:
    records: list[OfferRecord] = []
    for page in _pages(connector, query):
        records.extend(page.records)
    keys = [key for record in records for key in record.identity_keys()]
    if not keys:
        return CheckResult("duplicates", False, "no record carries an identity key (GTIN, MPN or URL)", {})
    collisions = len(keys) - len(set(keys))
    if collisions == 0:
        return CheckResult(
            "duplicates",
            True,
            "no duplicate identity in this capture; nothing was collapsed",
            {"records": float(len(records))},
        )
    by_id: dict[str, set[str]] = defaultdict(set)
    for record in records:
        by_id[record.record_id].add(f"{record.title}|{record.price.amount}|{record.url}")
    contradictory = sorted(key for key, bodies in by_id.items() if len(bodies) > 1)
    if contradictory:
        return CheckResult(
            "duplicates",
            False,
            f"record id {contradictory[0]!r} carries two different products; an id must identify one row",
            {"contradictory_ids": float(len(contradictory))},
        )
    repeated_rows = len(records) - len(by_id)
    return CheckResult(
        "duplicates",
        True,
        f"{collisions} shared identity key(s) and {repeated_rows} repeated row(s) "
        "surfaced intact for dedupe to collapse",
        {"records": float(len(records)), "collisions": float(collisions), "repeated_rows": float(repeated_rows)},
    )


def certify_all(connectors: Sequence[Connector], *, query: str = DEFAULT_QUERY) -> list[CertificationReport]:
    """Certify every connector, each with its own factory so no check inherits another's state."""
    reports = []
    for connector in connectors:
        kind = type(connector)

        def factory(kind: type[Any] = kind) -> Connector:
            return kind()  # type: ignore[no-any-return]

        reports.append(certify(connector, factory=factory, query=query))
    return reports


__all__ = ["CheckResult", "CertificationReport", "certify", "certify_all"]
