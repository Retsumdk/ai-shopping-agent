"""M6 - evidence: a claim with a class, a resolution per attribute, and a checker with teeth.

DOC-04 §3 is a table, so the tests are written against the table's rows one at a time: each condition
has a case that produces exactly that outcome and effect, and the cases that matter most are the ones
where a wrong answer would look helpful - a mandatory field nobody could establish, sources that
disagree, a price that has gone stale, a review pattern that is not a measurement.

The claim checker is the other half of AC-03. It is deliberately unsentimental: a sentence with a
percentage or a measurement in it is refused unless a *current* claim of a material class backs it, so
"72% wool" can only be said when the page or the label said so.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from shopping_agent.enrich.ocr import read_size_chart, recognise
from shopping_agent.enrich.page_parser import ParsedPage, parse_product_page
from shopping_agent.enrich.reviews import analyse_set, load_sets
from shopping_agent.evidence.claims import (
    ClaimBook,
    ClaimCheckError,
    check,
    claims_from_fields,
    require_support,
)
from shopping_agent.evidence.freshness import Freshness, FreshnessPolicy
from shopping_agent.evidence.resolve import (
    RESOLUTION_TABLE,
    Effect,
    Outcome,
    resolve_attribute,
    size_conflicts,
)
from shopping_agent.models.entities import Claim, ClaimStatus, Compliance, EvidenceClass

PAGES = Path(__file__).resolve().parents[1] / "shopping_agent" / "data" / "fixtures" / "pages"
NOW = datetime(2026, 12, 4, 15, 0, tzinfo=UTC)


def parsed_page(name: str) -> ParsedPage:
    return parse_product_page((PAGES / name).read_text(encoding="utf-8"), uri=f"https://fixture-page.example/{name}")


def claim(
    attribute: str,
    value: object,
    *,
    tier: str = "json-ld",
    evidence: EvidenceClass = EvidenceClass.VERIFIED,
    status: ClaimStatus = ClaimStatus.CURRENT,
    confidence: float = 0.95,
    unit: str | None = None,
    subject: str = "var_1",
) -> Claim:
    return Claim(
        subject_type="variant",
        subject_id=subject,
        attribute=attribute,
        value=value,
        unit=unit,
        evidence_class=evidence,
        status=status,
        confidence=confidence,
        observed_at=NOW,
        source_uri="https://fixture-page.example/page",
        extractor_type=tier,
        extractor_version="test",
    )


# ---------------------------------------------------------------------------
# from a page to claims
# ---------------------------------------------------------------------------


def test_a_parsed_page_becomes_claims_that_keep_their_tier_and_provenance() -> None:
    page = parsed_page("p-3001.html")
    claims = claims_from_fields(
        subject_type="variant",
        subject_id="var_coat",
        fields=page.fields,
        source_uri=page.uri,
    )
    book = ClaimBook()
    book.extend(claims)
    material = book.for_attribute("material")
    assert len(material) == 1
    assert material[0].value == "100% wool"
    assert material[0].evidence_class is EvidenceClass.VERIFIED
    assert material[0].extractor_type == "json-ld"
    assert material[0].source_uri == page.uri
    assert book.current() == tuple(claims)
    price = book.for_attribute("price")[0]
    assert price.value == Decimal("198.00")


# ---------------------------------------------------------------------------
# AC-03: a composition nobody stated is unknown, and copy never becomes a spec
# ---------------------------------------------------------------------------


def test_ac_03_composition_that_no_source_states_is_unverified_never_guessed() -> None:
    html = """
    <html><body><main><h1>Unlabelled Coat</h1>
      <p class="price">220.00 USD</p>
      <div class="description"><p>A lovely wool-blend coat for cold mornings.</p></div>
    </main></body></html>
    """
    page = parse_product_page(html, uri="https://example.test/unlabelled")
    claims = claims_from_fields(subject_type="variant", subject_id="var_x", fields=page.fields, source_uri="https://px.test/a")
    resolution = resolve_attribute("material", claims, mandatory=True)
    assert resolution.outcome is Outcome.UNVERIFIED
    assert resolution.effect is Effect.EXCLUDE_COMPLIANT
    assert resolution.chosen is None
    assert resolution.label == "Unknown / unverified"
    assert resolution.compliance() is Compliance.UNKNOWN
    assert resolution.compliance(user_allows_unknown=True) is Compliance.UNKNOWN


def test_ac_03_marketing_copy_is_rejected_as_composition_evidence_even_when_it_is_specific() -> None:
    copy = claim(
        "material",
        "72% wool, 28% polyamide",
        tier="description",
        evidence=EvidenceClass.AI_INFERENCE,
        confidence=0.45,
    )
    resolution = resolve_attribute("material", [copy], mandatory=True)
    assert resolution.outcome is Outcome.UNVERIFIED
    assert resolution.chosen is None
    reasons = " ".join(reason for _, reason in resolution.rejected)
    assert "never evidence" in reasons


def test_a_label_reading_that_clears_the_floor_is_accepted_for_composition() -> None:
    label = claim(
        "material",
        "100% wool",
        tier="label_ocr",
        evidence=EvidenceClass.EXTRACTED,
        confidence=0.91,
    )
    resolution = resolve_attribute("material", [label], mandatory=True)
    assert resolution.outcome is Outcome.ACCEPT
    assert resolution.effect is Effect.NORMAL
    assert resolution.label == "Extracted from source"
    assert resolution.compliance() is Compliance.PASS


# ---------------------------------------------------------------------------
# AC-07: the page and the chart disagree, visibly, and it costs something
# ---------------------------------------------------------------------------


def test_ac_07_a_page_measurement_that_contradicts_the_chart_is_shown_not_averaged() -> None:
    reading = recognise("chart-3001.svg", (PAGES / "chart-3001.svg").read_text(encoding="utf-8"))
    chart = read_size_chart(reading)
    assert chart.validated is True
    page = parsed_page("p-3001.html")
    assert page.fit_note is not None and "34 in" in page.fit_note
    conflicts = size_conflicts(chart.row_map(), {"XS": "34 in chest"})
    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert conflict.size == "XS"
    assert conflict.chart_cm == Decimal("84.00")
    assert conflict.declared_cm == Decimal("86.36")
    assert conflict.delta_cm == Decimal("2.36")
    assert conflict.effect is Effect.PENALTY
    assert "size chart says 84 cm" in conflict.sentence()
    assert "34 in" in conflict.sentence()


def test_ac_07_a_measurement_inside_the_tolerance_is_not_a_conflict() -> None:
    assert size_conflicts({"XS": Decimal("84.00")}, {"XS": "33.5 in"}) == ()
    assert size_conflicts({"XS": Decimal("84.00")}, {"M": "40 in"}) == (), "no row, nothing to compare"


def test_ac_07_a_conflicting_measurement_claim_resolves_to_conflict_and_is_penalised() -> None:
    chart_claim = claim(
        "measurements", {"XS": Decimal("84.00")}, tier="label_ocr", evidence=EvidenceClass.EXTRACTED
    )
    page_claim = claim(
        "measurements", {"XS": Decimal("86.36")}, tier="json-ld", evidence=EvidenceClass.VERIFIED
    )
    resolution = resolve_attribute("measurements", [chart_claim, page_claim], mandatory=True)
    assert resolution.outcome is Outcome.CONFLICT
    assert resolution.effect is Effect.HARD_FAIL
    assert resolution.compliance() is Compliance.CONFLICT
    assert resolution.chosen is None


# ---------------------------------------------------------------------------
# the resolution table, one row at a time
# ---------------------------------------------------------------------------


def test_the_resolution_table_has_the_eight_conditions_of_doc_04_three() -> None:
    assert [row.outcome for row in RESOLUTION_TABLE] == list(Outcome)
    assert [row.effect for row in RESOLUTION_TABLE] == [
        Effect.NORMAL,
        Effect.SUPPORT,
        Effect.PENALTY,
        Effect.NEUTRAL,
        Effect.EXCLUDE_COMPLIANT,
        Effect.EXCLUDE_CHOICE,
        Effect.RANKING_ONLY,
        Effect.STYLE_ONLY,
    ]


def review_claim(supporting: int = 5, relevant: int | None = None) -> Claim:
    review_set = load_sets()[0]
    claims = [item for item in analyse_set(review_set) if item.proposition.id == "toe_box_narrow"]
    assert claims, "the fixture has a toe-box pattern"
    built = claims[0].to_claim()
    value = dict(built.value)
    if relevant is not None:
        value["supporting"] = supporting
        value["relevant"] = relevant
    return built.model_copy(update={"value": value})


@pytest.mark.parametrize(
    ("name", "claims", "mandatory", "outcome", "effect"),
    [
        (
            "single current verified",
            [claim("material", "100% wool")],
            False,
            Outcome.ACCEPT,
            Effect.NORMAL,
        ),
        (
            "multiple agreeing",
            [
                claim("material", "100% wool", tier="json-ld"),
                claim("material", "100% wool", tier="microdata", evidence=EvidenceClass.EXTRACTED),
            ],
            False,
            Outcome.AGREEMENT,
            Effect.SUPPORT,
        ),
        (
            "material conflict",
            [
                claim("colour", "black", tier="json-ld"),
                claim("colour", "ivory", tier="json-ld"),
            ],
            False,
            Outcome.CONFLICT,
            Effect.PENALTY,
        ),
        ("unknown optional", [], False, Outcome.UNKNOWN, Effect.NEUTRAL),
        ("unknown mandatory", [], True, Outcome.UNVERIFIED, Effect.EXCLUDE_COMPLIANT),
        (
            "stale critical",
            [claim("price", Decimal("198.00"), status=ClaimStatus.STALE, evidence=EvidenceClass.STALE)],
            False,
            Outcome.STALE,
            Effect.EXCLUDE_CHOICE,
        ),
        (
            "review pattern",
            [review_claim()],
            False,
            Outcome.REVIEW_PATTERN,
            Effect.RANKING_ONLY,
        ),
        (
            "visual inference",
            [
                claim(
                    "style.structure",
                    "structured",
                    tier="vision",
                    evidence=EvidenceClass.AI_INFERENCE,
                    confidence=0.5,
                )
            ],
            False,
            Outcome.VISUAL_ONLY,
            Effect.STYLE_ONLY,
        ),
    ],
)
def test_each_row_of_the_resolution_table_is_produced_by_a_real_case(
    name: str,
    claims: list[Claim],
    mandatory: bool,
    outcome: Outcome,
    effect: Effect,
) -> None:
    attribute = claims[0].attribute if claims else "material"
    resolution = resolve_attribute(attribute, claims, mandatory=mandatory)
    assert resolution.outcome is outcome, name
    assert resolution.effect is effect, name
    row = next(entry for entry in RESOLUTION_TABLE if entry.outcome is outcome)
    assert resolution.rule == row


def test_precedence_settles_a_disagreement_without_calling_it_a_conflict() -> None:
    manufacturer = claim("material", "100% wool", tier="manufacturer_spec", confidence=0.99)
    copy = claim("material", "80% wool, 20% nylon", tier="microdata", evidence=EvidenceClass.EXTRACTED)
    resolution = resolve_attribute("material", [manufacturer, copy])
    assert resolution.outcome is Outcome.ACCEPT
    assert resolution.precedence_applied is True
    assert resolution.chosen is manufacturer


def test_a_review_pattern_below_the_support_threshold_is_unknown_not_a_small_claim() -> None:
    thin = review_claim(supporting=4, relevant=4)
    resolution = resolve_attribute("fit.toe_box_width", [thin], min_review_support=5)
    assert resolution.outcome is Outcome.UNKNOWN
    assert resolution.effect is Effect.RANKING_ONLY
    assert "suppressed" in resolution.reason


def test_a_review_claim_never_becomes_a_measurement() -> None:
    resolution = resolve_attribute("material", [review_claim()], mandatory=True)
    assert resolution.outcome is Outcome.UNVERIFIED
    assert resolution.chosen is None


# ---------------------------------------------------------------------------
# the checker: prose is only as good as the claims under it
# ---------------------------------------------------------------------------


def test_a_sentence_backed_by_current_claims_passes() -> None:
    page = parsed_page("p-3001.html")
    claims = claims_from_fields(
        subject_type="variant", subject_id="var_c", fields=page.fields, source_uri=page.uri
    )
    report = check("This coat is 100% wool and costs $198.00 with free shipping.", claims)
    assert report.supported is True
    assert report.sentences_checked == 1
    assert report.claims_used


def test_a_percentage_no_claim_supports_is_refused_with_the_offending_words() -> None:
    claims = [claim("material", "100% wool")]
    with pytest.raises(ClaimCheckError) as caught:
        require_support("The shell is 80% wool and very warm.", claims)
    assert "80% wool" in str(caught.value)
    assert caught.value.report.supported is False


def test_a_stale_claim_cannot_back_prose_about_today() -> None:
    stale = claim("price", Decimal("198.00"), status=ClaimStatus.STALE, evidence=EvidenceClass.STALE)
    report = check("It costs $198.00 today.", [stale])
    assert report.supported is False
    assert report.unsupported[0].kind == "money"


def test_a_measurement_needs_a_claim_in_the_same_unit() -> None:
    measured = claim(
        "measurements.chest.xs", Decimal("84.00"), unit="cm", tier="label_ocr", evidence=EvidenceClass.EXTRACTED
    )
    assert check("The XS chest measures 84 cm.", [measured]).supported is True
    assert check("The XS chest measures 104 cm.", [measured]).supported is False


def test_a_review_claim_backs_no_number_at_all() -> None:
    report = check("72% of reviewers say the toe box runs narrow.", [review_claim()])
    assert report.supported is False
    assert report.unsupported[0].kind == "percentage"


def test_plain_prose_without_facts_needs_no_claim() -> None:
    report = check("Warm, well cut, and easy to wear.", [])
    assert report.supported is True
    assert report.sentences_checked == 1


# ---------------------------------------------------------------------------
# freshness
# ---------------------------------------------------------------------------


def test_a_price_goes_stale_four_hours_after_it_was_seen_and_a_fabric_does_not() -> None:
    policy = FreshnessPolicy.from_connector(critical_ttl_minutes=240, detail_ttl_minutes=1440)
    five_hours = NOW - timedelta(hours=5)
    price = Freshness.of("price", five_hours, now=NOW, policy=policy)
    assert price.stale is True
    assert price.critical is True
    assert price.label == "Refresh needed"
    assert price.status is ClaimStatus.STALE
    assert "300 minutes old" in price.sentence()
    material = Freshness.of("material", five_hours, now=NOW, policy=policy)
    assert material.stale is False
    assert material.critical is False
    assert material.label == "Current"


def test_a_naive_timestamp_is_refused_rather_than_read_as_utc() -> None:
    policy = FreshnessPolicy.from_connector(critical_ttl_minutes=60, detail_ttl_minutes=60)
    naive = datetime(2026, 12, 4, 10, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        Freshness(attribute="price", observed_at=naive, policy=policy, now=NOW)
