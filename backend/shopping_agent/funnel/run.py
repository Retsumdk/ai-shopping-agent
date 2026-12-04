"""One funnel run: plan the queries, read the sources, collapse duplicates, filter, shortlist, describe.

The order of operations is the contract, not an implementation detail:

1. **plan** - a query per source derived from the requirement board (rules only; no model is called
   to turn "wool coat" into "wool coat");
2. **read** - each source is asked only up to its configured caps, and a source that fails is
   recorded as failed, not silently counted as empty (AC-05: the mission continues with *reduced
   coverage, said out loud*);
3. **deduplicate** - before anything is counted, so two listings of one variant are one variant
   (FR-C02, AC-04);
4. **filter** - the deterministic prefilter, on every offer, keeping the reason each one left;
5. **shortlist** - cheap score, diversity caps, uncertainty per candidate;
6. **describe** - the market overview, computed from the same stored records, with the coverage
   warning attached and the input ids kept so the numbers can be reproduced.

Nothing here fetches a page for its details (that is M6) and nothing here scores a recommendation
(that is M7). The run is a pure function of the connectors, the board and the config, except for the
clock, which is passed in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from ..connectors.base import (
    Connector,
    ConnectorDisabled,
    ConnectorError,
    ConnectorUnavailable,
    OfferPage,
    OfferRecord,
    RateLimited,
)
from ..market.stats import (
    Coverage,
    CoverageFloor,
    MarketOverview,
    MarketSample,
    SampleItem,
    load_floor,
    market_overview,
)
from ..models.entities import Criterion, Priority
from ..models.money import Money, utcnow
from ..normalize.categories import Playbook, classify, playbooks
from ..normalize.currency import RateTable
from ..normalize.dedupe import DuplicateGroup, NormalisedOffer, dedupe
from .budgets import BudgetConfig, Caps, load_budgets
from .filter import FilterResult, facts_of, prefilter
from .plan import FunnelPlan, QuerySpec, plan_funnel
from .shortlist import Shortlist, shortlist


@dataclass(frozen=True)
class SourceOutcome:
    """What one source did, including the honest zero."""

    source_id: str
    queries: tuple[str, ...]
    requests: int
    pages: int
    records: int
    error: str | None = None
    retryable: bool = False
    retries: int = 0
    repeats: int = 0
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def label(self) -> str:
        if self.error is not None:
            retry = " (retry)" if self.retryable else ""
            return f"{self.source_id}: failed - {self.error}{retry}"
        if not self.queries:
            return f"{self.source_id}: no query applied"
        cap = ", capped by its budget" if self.truncated else ""
        again = f", {self.retries} retried" if self.retries else ""
        return f"{self.source_id}: {self.records} offers over {self.requests} request(s){again}{cap}"


@dataclass(frozen=True)
class FunnelRun:
    plan: FunnelPlan
    sources: tuple[SourceOutcome, ...]
    records_seen: int
    dedupe_seen: int
    duplicates: int
    filtered: FilterResult
    shortlist: Shortlist
    overview: MarketOverview

    @property
    def failed_sources(self) -> tuple[SourceOutcome, ...]:
        return tuple(source for source in self.sources if not source.ok)

    @property
    def retryable(self) -> tuple[str, ...]:
        return tuple(source.source_id for source in self.sources if source.retryable)

    @property
    def coverage_note(self) -> str:
        return self.overview.coverage.note


@dataclass(frozen=True)
class _PageAttempt:
    """One search call, after its retries: the page, or the reason it never arrived."""

    page: OfferPage | None
    reason: str | None
    retryable: bool
    retries: int


def _fetch(
    connector: Connector,
    text: str,
    cursor: str | None,
    page_size: int,
    retries: int,
) -> _PageAttempt:
    """Ask for one page, retrying a transient refusal inside the run.

    A rate limit or a 503 is the source saying "not now", so one retry is worth it before the
    mission gives up on the source; the retry count is returned so the cost is visible.
    """
    used = 0
    last: str | None = None
    for attempt in range(retries + 1):
        try:
            return _PageAttempt(
                page=connector.search(text, cursor=cursor, page_size=page_size),
                reason=None,
                retryable=False,
                retries=used,
            )
        except RateLimited as exc:
            last = f"rate limited on {text!r}; retry after {exc.retry_after_ms} ms"
        except ConnectorUnavailable as exc:
            last = f"unavailable on {text!r}: {exc}"
        except ConnectorDisabled as exc:
            return _PageAttempt(page=None, reason=f"disabled: {exc}", retryable=False, retries=used)
        except ConnectorError as exc:
            return _PageAttempt(
                page=None, reason=f"{type(exc).__name__}: {exc}", retryable=False, retries=used
            )
        if attempt < retries:
            used += 1
    return _PageAttempt(page=None, reason=last or "failed", retryable=True, retries=used)


def _read_source(
    connector: Connector,
    specs: Sequence[QuerySpec],
    caps: Caps,
    *,
    retries: int = 1,
) -> tuple[list[OfferRecord], SourceOutcome]:
    """Read one source inside its caps. A failure keeps the records already read and names itself."""
    source_id = connector.manifest.source_id
    texts: tuple[str, ...] = tuple(dict.fromkeys(spec.text for spec in specs))
    if not texts:
        return [], SourceOutcome(source_id=source_id, queries=(), requests=0, pages=0, records=0)

    records: list[OfferRecord] = []
    seen: set[str] = set()
    repeats = 0
    requests = pages = retries_used = 0
    truncated = False
    for text in texts:
        cursor: str | None = None
        for _ in range(caps.max_pages):
            attempt = _fetch(connector, text, cursor, caps.records_per_query, retries)
            retries_used += attempt.retries
            if attempt.page is None:
                return records, SourceOutcome(
                    source_id=source_id,
                    queries=texts,
                    requests=requests,
                    pages=pages,
                    records=len(records),
                    error=attempt.reason,
                    retryable=attempt.retryable,
                    retries=retries_used,
                    repeats=repeats,
                )
            page = attempt.page
            requests += 1
            pages += 1
            for record in page.records:
                if record.record_id in seen:
                    repeats += 1
                else:
                    seen.add(record.record_id)
                records.append(record)
            if len(records) >= caps.records_per_source:
                records = records[: caps.records_per_source]
                truncated = True
                break
            cursor = page.cursor
            if cursor is None:
                break
        if truncated:
            break
    return records, SourceOutcome(
        source_id=source_id,
        queries=texts,
        requests=requests,
        pages=pages,
        records=len(records),
        truncated=truncated,
        retries=retries_used,
        repeats=repeats,
    )


def board_category(criteria: Sequence[Criterion]) -> str | None:
    """The category the board fixed, if it fixed one. Never guessed from another line."""
    for criterion in criteria:
        if criterion.field == "category" and criterion.priority is not Priority.DELEGATED:
            value = criterion.value
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def playbook_for(category: str | None, books: Mapping[str, Playbook] | None = None) -> Playbook | None:
    """The playbook the routed category resolves to, so coverage is measured on its attributes."""
    if not category:
        return None
    catalog = books if books is not None else playbooks()
    if category in catalog:
        return catalog[category]
    return classify(category, books=catalog).playbook


def budget_ceiling(criteria: Sequence[Criterion]) -> Money | None:
    """The price ceiling the board states, when it states it in a currency we can read."""
    for criterion in criteria:
        if criterion.field == "price" and criterion.operator == "lte" and criterion.priority in {
            Priority.MANDATORY,
            Priority.PREFERRED,
        }:
            try:
                return Money(amount=Decimal(str(criterion.value)), currency=criterion.unit or "USD")
            except (ValueError, ArithmeticError):
                return None
    return None


def _freshest(offers: Sequence[NormalisedOffer]) -> NormalisedOffer:
    return sorted(
        offers,
        key=lambda offer: (
            -offer.record.observed_at.timestamp(),
            offer.source_id,
            offer.record.record_id,
        ),
    )[0]


def _cheapest(offers: Sequence[NormalisedOffer], currency: str) -> NormalisedOffer | None:
    in_currency = [offer for offer in offers if offer.record.price.currency == currency]
    if not in_currency:
        return None
    return min(
        in_currency,
        key=lambda offer: (offer.record.price.amount, offer.source_id, offer.record.record_id),
    )


_QUOTED_FACTS = frozenset({"price_amount", "price_currency", "availability"})


def _variant_facts(survivors: Sequence[NormalisedOffer], priced: NormalisedOffer) -> dict[str, object]:
    """What the variant's listings collectively state, priced by the offer being quoted.

    A variant listed twice is often described fully on one listing and barely on the other. The
    coverage figure describes the *variant*, so a blank field on the cheapest listing is filled
    from a sibling that did state it - read from a stored observation, never guessed. Price and
    availability stay those of the quoted listing, because that is what the reader would pay.
    """
    ordered = sorted(survivors, key=lambda offer: (offer.source_id, offer.record.record_id))
    facts: dict[str, object] = {}
    for offer in ordered:
        for key, value in facts_of(offer.record).items():
            if key in _QUOTED_FACTS:
                continue
            current = facts.get(key)
            blank = current is None or current == "" or (
                isinstance(current, (tuple, list, dict)) and not current
            )
            if blank and value not in (None, ""):
                facts[key] = value
    quoted = facts_of(priced.record)
    for key in _QUOTED_FACTS:
        facts[key] = quoted.get(key)
    facts["record_id"] = priced.record.record_id
    facts["source_id"] = priced.source_id
    return facts


def sample_items(groups: Sequence[DuplicateGroup], kept: frozenset[str]) -> tuple[SampleItem, ...]:
    """One item per surviving variant, priced by the cheapest surviving listing in its currency.

    Two listings of one variant can carry two prices. The statistic reads the cheapest surviving
    listing and names its record id, so the number can be re-derived from the stored offers - and
    the count is per variant, so the duplicate cannot inflate it (AC-04).
    """
    items: list[SampleItem] = []
    for group in groups:
        survivors = [offer for offer in group.offers if offer.record.record_id in kept]
        if not survivors:
            continue
        freshest = _freshest(survivors)
        priced = _cheapest(survivors, freshest.record.price.currency) or freshest
        items.append(
            SampleItem(
                record_id=priced.record.record_id,
                source_id=priced.source_id,
                identity_key=group.identity_key,
                title=priced.record.title,
                observed_at=priced.record.observed_at,
                facts=_variant_facts(survivors, priced),
            )
        )
    return tuple(items)


def run_funnel(
    connectors: Sequence[Connector],
    criteria: Sequence[Criterion],
    *,
    budgets: BudgetConfig | None = None,
    floor: CoverageFloor | None = None,
    category: str | None = None,
    rates: RateTable | None = None,
    allow_illustrative: bool = False,
    books: Mapping[str, Playbook] | None = None,
    now: datetime | None = None,
    requirement_version: str = "unversioned",
) -> FunnelRun:
    """Run one mission's retrieval and overview. The same inputs produce the same overview."""
    moment = now or utcnow()
    config = budgets or load_budgets()
    resolved = category or board_category(criteria)
    ordered = sorted(connectors, key=lambda connector: connector.manifest.source_id)
    source_ids = [connector.manifest.source_id for connector in ordered]
    plan = plan_funnel(criteria, source_ids, config, category=resolved)

    records: list[OfferRecord] = []
    outcomes: list[SourceOutcome] = []
    for connector in ordered:
        source_id = connector.manifest.source_id
        caps = config.caps_for(source_id, resolved)
        found, outcome = _read_source(connector, plan.for_source(source_id), caps)
        records.extend(found)
        outcomes.append(outcome)

    collapsed = dedupe(records)
    filtered = prefilter(
        records,
        criteria,
        rates=rates,
        category=resolved,
        allow_illustrative=allow_illustrative,
        today=moment.date(),
    )
    kept_ids = frozenset(record.record_id for record in filtered.kept)
    unknown: dict[str, list[str]] = {}
    for flag in filtered.unknown:
        unknown.setdefault(flag.record_id, []).append(flag.field)
    picked = shortlist(
        collapsed.groups,
        kept_ids,
        config.mission_caps(resolved),
        budget=budget_ceiling(criteria),
        playbook=playbook_for(resolved, books),
        now=moment,
        unknown_by_record={key: tuple(values) for key, values in unknown.items()},
        rates=rates,
        allow_illustrative=allow_illustrative,
    )
    answered = tuple(outcome.source_id for outcome in outcomes if outcome.ok)
    failed = tuple((outcome.source_id, outcome.error or "failed") for outcome in outcomes if not outcome.ok)
    coverage = Coverage(
        sources_asked=tuple(outcome.source_id for outcome in outcomes),
        sources_ok=answered,
        failures=failed,
    )
    retrieved_ids = frozenset(record.record_id for record in records)
    sample = MarketSample(
        items=sample_items(collapsed.groups, kept_ids),
        records_seen=collapsed.records_seen,
        coverage=coverage,
        requirement_version=requirement_version,
        config_version=config.version,
    )
    overview = market_overview(
        sample,
        floor=floor or load_floor(),
        criteria=criteria,
        rates=rates,
        category=resolved,
        allow_illustrative=allow_illustrative,
        baseline=sample_items(collapsed.groups, retrieved_ids),
    )
    return FunnelRun(
        plan=plan,
        sources=tuple(outcomes),
        records_seen=collapsed.records_seen,
        dedupe_seen=collapsed.records_seen,
        duplicates=collapsed.duplicates,
        filtered=filtered,
        shortlist=picked,
        overview=overview,
    )
