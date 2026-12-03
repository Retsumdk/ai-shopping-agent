"""Category playbooks: what a category must know, loaded as data (DOC-03 attribute playbooks).

A playbook is configuration, not code — adding a category must not add a branch to the engine.
The files are a flat ``key: value`` subset of YAML (lists are comma-separated, weights are
``attribute=number``). A nested document is refused rather than half-read, the same rule the PoC
config follows.

Validation is the point: a playbook that asks for a weight on an attribute it never lists, or
whose weights do not sum to one, would silently bend every ranking that uses it. ``load_playbook``
refuses such a file, so the mistake is a failed test rather than a wrong recommendation.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .sizes import SCALES

PLAYBOOK_DIR = Path(__file__).resolve().parent.parent / "data" / "playbooks"
REQUIRED_KEYS = ("id", "label", "aliases", "attributes", "mandatory", "weights")
_LIST_KEYS = ("aliases", "attributes", "mandatory", "evidence", "size_scales")
EVIDENCE_ONLY = frozenset({"size_chart"})
_ID = re.compile(r"^[a-z][a-z0-9_-]*$")


class PlaybookError(ValueError):
    """A playbook the engine refuses to load."""


@dataclass(frozen=True)
class Playbook:
    id: str
    label: str
    aliases: tuple[str, ...]
    attributes: tuple[str, ...]
    mandatory: tuple[str, ...]
    evidence: tuple[str, ...]
    size_scales: tuple[str, ...]
    weights: Mapping[str, float]
    path: Path

    def weight(self, attribute: str) -> float:
        """The declared weight, or zero when the playbook does not rank on it."""
        return self.weights.get(attribute, 0.0)

    def covers(self, attribute: str) -> bool:
        return attribute in self.attributes

    def unresolved(self, available: tuple[str, ...]) -> tuple[str, ...]:
        """Mandatory attributes a source did not supply — the honest missing-data list."""
        return tuple(attribute for attribute in self.mandatory if attribute not in available)


@dataclass(frozen=True)
class CategoryMatch:
    playbook: Playbook | None
    score: float
    alias: str | None
    reason: Literal["match", "none", "ambiguous"]
    candidates: tuple[str, ...] = ()


def _pairs(text: str, source: Path) -> Iterator[tuple[str, str]]:
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[:1] in (" ", "\t") or stripped.startswith("- "):
            raise PlaybookError(f"{source}: line {number}: nested YAML is not read by this loader")
        key, separator, value = stripped.partition(":")
        if not separator:
            raise PlaybookError(f"{source}: line {number}: expected 'key: value', got {line!r}")
        yield key.strip(), value.strip()


def _items(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _weights(value: str, source: Path) -> dict[str, float]:
    weights: dict[str, float] = {}
    for item in _items(value):
        name, separator, raw = item.partition("=")
        if not separator:
            raise PlaybookError(f"{source}: weight {item!r} is not attribute=number")
        try:
            number = float(raw)
        except ValueError as exc:
            raise PlaybookError(f"{source}: weight {item!r} is not a number") from exc
        if number <= 0:
            raise PlaybookError(f"{source}: weight for {name!r} must be positive")
        weights[name.strip()] = number
    return weights


def load_playbook(path: Path | str) -> Playbook:
    source = Path(path)
    fields: dict[str, str] = {}
    for key, value in _pairs(source.read_text(encoding="utf-8"), source):
        if key in fields:
            raise PlaybookError(f"{source}: duplicate key {key!r}")
        fields[key] = value
    missing = [key for key in REQUIRED_KEYS if key not in fields]
    if missing:
        raise PlaybookError(f"{source}: missing {', '.join(missing)}")
    identifier = fields["id"]
    if not _ID.match(identifier):
        raise PlaybookError(f"{source}: id {identifier!r} is not a slug")
    if identifier != source.stem:
        raise PlaybookError(f"{source}: id {identifier!r} does not match the file name")
    aliases = _items(fields["aliases"])
    attributes = _items(fields["attributes"])
    mandatory = _items(fields["mandatory"])
    evidence = _items(fields["evidence"]) if fields.get("evidence") else ()
    scales = _items(fields.get("size_scales", ""))
    weights = _weights(fields["weights"], source)
    if not aliases:
        raise PlaybookError(f"{source}: a playbook needs at least one alias")
    if not attributes:
        raise PlaybookError(f"{source}: a playbook needs attributes")
    unknown_mandatory = [name for name in mandatory if name not in attributes]
    if unknown_mandatory:
        raise PlaybookError(f"{source}: mandatory attributes not in the attribute list: {unknown_mandatory}")
    unknown_evidence = [name for name in evidence if name not in attributes and name not in EVIDENCE_ONLY]
    if unknown_evidence:
        raise PlaybookError(f"{source}: evidence attributes not in the attribute list: {unknown_evidence}")
    unknown_weights = [name for name in weights if name not in attributes]
    if unknown_weights:
        raise PlaybookError(f"{source}: weights for attributes the playbook never lists: {unknown_weights}")
    unknown_scales = [name for name in scales if name not in SCALES]
    if unknown_scales:
        raise PlaybookError(f"{source}: unknown size scales {unknown_scales}")
    total = sum(weights.values())
    if not 0.95 <= total <= 1.05:
        raise PlaybookError(f"{source}: weights sum to {total:.3f}, not 1.0")
    if not mandatory:
        raise PlaybookError(f"{source}: a playbook needs at least one mandatory attribute")
    return Playbook(
        id=identifier,
        label=fields["label"],
        aliases=aliases,
        attributes=attributes,
        mandatory=mandatory,
        evidence=evidence,
        size_scales=scales,
        weights=weights,
        path=source,
    )


def playbooks(directory: Path | str = PLAYBOOK_DIR) -> dict[str, Playbook]:
    """Load every playbook in a directory, keyed by id. A duplicate id is an error, not a winner."""
    root = Path(directory)
    loaded: dict[str, Playbook] = {}
    for path in sorted(root.glob("*.yaml")):
        book = load_playbook(path)
        if book.id in loaded:
            raise PlaybookError(f"{root}: two playbooks claim the id {book.id!r}")
        loaded[book.id] = book
    if not loaded:
        raise PlaybookError(f"{root}: no playbooks found")
    return loaded


def _phrase(alias: str) -> re.Pattern[str]:
    body = r"[\s-]+".join(re.escape(word) for word in alias.split())
    return re.compile(rf"(?<![a-z0-9]){body}(?![a-z0-9])", re.IGNORECASE)


def classify(
    text: str,
    preferred: str | None = None,
    books: Mapping[str, Playbook] | None = None,
) -> CategoryMatch:
    """Match a title (and the source's own category string) to one playbook.

    A tie between two playbooks is reported as ``ambiguous`` and the caller must ask or use the
    source's category — the one thing this module will not do is break a tie by ordering.
    """
    catalog = books if books is not None else playbooks()
    haystack = text.strip()
    if not haystack:
        return CategoryMatch(None, 0.0, None, "none")
    scores: dict[str, tuple[float, str]] = {}
    for book in catalog.values():
        best: tuple[float, str] | None = None
        for alias in book.aliases:
            if not _phrase(alias).search(haystack):
                continue
            score = 1.0 + 0.5 * len(alias.split())
            if alias.lower() == book.label.lower():
                score += 0.25
            if best is None or score > best[0]:
                best = (score, alias)
        if preferred:
            for alias in book.aliases:
                if preferred.strip().lower() == alias:
                    score, alias_hit = (best[0] + 5.0, alias) if best else (5.0, alias)
                    best = (score, alias_hit)
                    break
        if best is not None:
            scores[book.id] = best
    if not scores:
        return CategoryMatch(None, 0.0, None, "none")
    ranked = sorted(scores.items(), key=lambda item: item[1][0], reverse=True)
    if len(ranked) > 1 and ranked[0][1][0] == ranked[1][1][0]:
        return CategoryMatch(None, ranked[0][1][0], None, "ambiguous", tuple(item[0] for item in ranked))
    winner, (score, alias) = ranked[0]
    return CategoryMatch(catalog[winner], score, alias, "match")
