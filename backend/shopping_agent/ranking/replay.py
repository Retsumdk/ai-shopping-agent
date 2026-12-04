"""A ranking that can be reproduced, not just remembered.

DOC-04 §5 requires the ranking configuration to travel with the mission so a result can be replayed.
That is only true if the record contains *everything* the score depended on: the config payload
(weights, penalties, policies, tax rows), every item's factor utilities and evidence quantities, and
the exact scores that came out. Replaying then means re-running :func:`score.rank` on the stored
payload and comparing the strings.

The comparison is on the `Decimal` string of each score, not a float tolerance: two runs that agree
to 1e-9 are two different rankings waiting to disagree on the next candidate, and a client asking
"why did this change?" deserves a bit-for-bit answer.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from .config import RankingConfig
from .score import Score, rank, score_item


class ReplayError(ValueError):
    """A record this module refuses: no config, no items, or a payload that is not a ranking."""


@dataclass(frozen=True)
class ReplayItem:
    """One candidate exactly as the score saw it."""

    record_id: str
    factors: Mapping[str, float | None]
    evidence_confidence: float = 1.0
    risk: float = 0.0
    conflicts: int = 0
    stale: int = 0

    def to_payload(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "factors": dict(sorted(self.factors.items())),
            "evidence_confidence": self.evidence_confidence,
            "risk": self.risk,
            "conflicts": self.conflicts,
            "stale": self.stale,
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> ReplayItem:
        try:
            record_id = str(payload["record_id"])
            factors = payload["factors"]
        except KeyError as exc:
            raise ReplayError(f"replay item is missing {exc.args[0]!r}") from exc
        if not isinstance(factors, Mapping):
            raise ReplayError(f"replay item {record_id!r}: factors must be a mapping")
        return cls(
            record_id=record_id,
            factors={str(name): (None if value is None else float(value)) for name, value in factors.items()},
            evidence_confidence=float(payload.get("evidence_confidence", 1.0)),
            risk=float(payload.get("risk", 0.0)),
            conflicts=int(payload.get("conflicts", 0)),
            stale=int(payload.get("stale", 0)),
        )


@dataclass(frozen=True)
class RankingRecord:
    """Everything a replay needs, and the ranking it produced."""

    mission_id: str
    config_payload: Mapping[str, Any]
    items: tuple[ReplayItem, ...]
    ranking: tuple[dict[str, str], ...]

    def to_payload(self) -> dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "config": dict(self.config_payload),
            "items": [item.to_payload() for item in self.items],
            "ranking": [dict(row) for row in self.ranking],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_payload(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str) -> RankingRecord:
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ReplayError(f"not a ranking record: {exc.msg}") from exc
        return cls.from_payload(cast(Mapping[str, Any], payload))

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> RankingRecord:
        for key in ("mission_id", "config", "items", "ranking"):
            if key not in payload:
                raise ReplayError(f"ranking record is missing {key!r}")
        config = payload["config"]
        items = payload["items"]
        ranking = payload["ranking"]
        if not isinstance(config, Mapping):
            raise ReplayError("ranking record: config must be a mapping")
        if not isinstance(items, list):
            raise ReplayError("ranking record: items must be a list")
        if not isinstance(ranking, list):
            raise ReplayError("ranking record: ranking must be a list")
        return cls(
            mission_id=str(payload["mission_id"]),
            config_payload=dict(config),
            items=tuple(ReplayItem.from_payload(cast(Mapping[str, Any], item)) for item in items),
            ranking=tuple({str(k): str(v) for k, v in cast(Mapping[str, Any], row).items()} for row in ranking),
        )


@dataclass(frozen=True)
class ReplayReport:
    identical: bool
    config_digest: str
    mismatches: tuple[str, ...]

    @property
    def sentence(self) -> str:
        if self.identical:
            return f"Replay reproduced the ranking exactly (config {self.config_digest})."
        return "Replay differs: " + "; ".join(self.mismatches)


def record(
    mission_id: str,
    config: RankingConfig,
    items: Iterable[ReplayItem],
    scores: Sequence[Score],
) -> RankingRecord:
    """Freeze one ranking: the config that produced it, the inputs, and the ordered output."""
    frozen = tuple(items)
    if not frozen:
        raise ReplayError("a ranking record needs at least one item")
    order = {row.record_id: row for row in scores}
    ranking = tuple(
        {"record_id": cid, "score": str(order[cid].score)}
        for cid in _order(scores)
        if cid in order
    )
    return RankingRecord(
        mission_id=mission_id,
        config_payload=dict(config.to_payload()),
        items=frozen,
        ranking=ranking,
    )


def _order(scores: Sequence[Score]) -> tuple[str, ...]:
    return tuple(row.record_id for row in scores)


def replay(record: RankingRecord) -> ReplayReport:
    """Recompute the ranking from the record and compare, string for string."""
    config = RankingConfig.from_payload(record.config_payload)
    recomputed: list[Score] = [
        score_item(
            item.record_id,
            item.factors,
            config=config,
            evidence_confidence=item.evidence_confidence,
            risk=item.risk,
            conflicts=item.conflicts,
            stale=item.stale,
        )
        for item in record.items
    ]
    ranked = rank(recomputed)
    if len(ranked) != len(record.ranking):
        return ReplayReport(
            False,
            config.digest(),
            (f"expected {len(record.ranking)} ranked rows, recomputed {len(ranked)}",),
        )
    mismatches: list[str] = [
        f"{row['record_id']}: recorded {row['score']}, recomputed {fresh.score}"
        for row, fresh in zip(record.ranking, ranked, strict=True)
        if row["record_id"] != fresh.record_id or row["score"] != str(fresh.score)
    ]
    return ReplayReport(not mismatches, config.digest(), tuple(mismatches))
