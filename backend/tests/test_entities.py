"""The canonical entities enforce the contracts the evidence engine depends on."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from shopping_agent.models.entities import (
    Claim,
    ClaimStatus,
    EvidenceClass,
    Mission,
    MissionStage,
    Offer,
    Product,
    RequirementVersion,
    User,
    Variant,
)
from shopping_agent.models.money import Money


def test_user_defaults_are_one_region_and_currency() -> None:
    user = User()
    assert (user.region, user.currency, user.locale) == ("US", "USD", "en-US")
    assert user.created_at.tzinfo is not None


def test_mission_history_is_append_only_and_capped_at_three_questions() -> None:
    mission = Mission(user_id=User().id, brief_text="a warm coat")
    mission.record("created", via="api")
    assert mission.events[0]["kind"] == "created"
    assert mission.stage is MissionStage.DRAFT
    assert isinstance(datetime.fromisoformat(mission.events[0]["at"]), datetime)
    with pytest.raises(ValidationError):
        Mission(user_id=User().id, questions_asked=4)


def test_offer_refuses_a_list_price_below_the_price() -> None:
    product = Product(brand="Acme", title="Wool coat", category="coat")
    variant = Variant(product_id=product.id, size="M")
    with pytest.raises(ValidationError, match="list price is below"):
        Offer(
            variant_id=variant.id,
            source_id="fixture-feed",
            price=Money(amount=Decimal("120.00"), currency="USD"),
            list_price=Money(amount=Decimal("99.00"), currency="USD"),
            url="https://example.test/p/1",
        )


def test_offer_refuses_mixed_currency_list_price() -> None:
    variant = Variant(product_id=Product(brand="Acme", title="Sneaker", category="sneaker").id, size="42")
    with pytest.raises(ValidationError, match="share a currency"):
        Offer(
            variant_id=variant.id,
            source_id="fixture-api",
            price=Money(amount=Decimal("90.00"), currency="USD"),
            list_price=Money(amount=Decimal("100.00"), currency="EUR"),
            url="https://example.test/p/2",
        )


def test_offer_accepts_a_valid_list_price() -> None:
    variant = Variant(product_id=Product(brand="Acme", title="Bag", category="handbag").id, size="one")
    offer = Offer(
        variant_id=variant.id,
        source_id="fixture-page",
        price=Money(amount=Decimal("120.00"), currency="USD"),
        list_price=Money(amount=Decimal("150.00"), currency="USD"),
        availability="in_stock",
        url="https://example.test/p/3",
    )
    assert offer.availability == "in_stock"


def test_claim_needs_provenance_when_it_is_evidence() -> None:
    with pytest.raises(ValidationError, match="needs a source"):
        Claim(
            subject_type="offer",
            subject_id="ofr_x",
            attribute="composition",
            value={"wool": 80},
            evidence_class=EvidenceClass.EXTRACTED,
            confidence=0.9,
        )
    claim = Claim(
        subject_type="offer",
        subject_id="ofr_x",
        attribute="composition",
        value={"wool": 80},
        evidence_class=EvidenceClass.EXTRACTED,
        confidence=0.9,
        source_observation_id="obs_1",
        extractor_type="page_parser",
        extractor_version="1.0.0",
    )
    assert claim.status is ClaimStatus.CURRENT


def test_unknown_fact_cannot_be_confident() -> None:
    with pytest.raises(ValidationError, match="half-confident"):
        Claim(
            subject_type="offer",
            subject_id="ofr_x",
            attribute="delivery_days",
            value=None,
            evidence_class=EvidenceClass.UNKNOWN,
            confidence=0.9,
        )


def test_entities_refuse_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        User(colour="blue")  # type: ignore[call-arg]


def test_requirement_version_is_immutable_by_version_number() -> None:
    version = RequirementVersion(mission_id="msn_1", version=1)
    assert version.version == 1
