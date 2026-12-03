"""Identity and duplicate collapse (FR-C02, AC-04 data side).

Two listings of one thing are one thing. This module decides *when* two offer records are the
same variant, writes down why (a basis and a confidence), and collapses them so a market count
measures the market rather than the number of shops that listed it.

The rules, strongest first:

``gtin`` 0.99 > ``mpn_brand`` 0.90 > ``url`` 0.85 > ``brand_model_variant`` 0.72

Nothing below 0.70 is merged. A variant with a different size or colour is never merged even when
the GTIN agrees — that is a source error, and it is reported as a conflict instead of silently
choosing one of the two. A source that omits a field is not a source that disagrees: an unknown
colour is compatible with a known one.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from ..connectors.base import OfferRecord

MERGE_THRESHOLD = 0.70
STRONG_BASIS = {"gtin": 0.99, "mpn_brand": 0.90, "url": 0.85, "brand_model_variant": 0.72}
WEAK_CONFIDENCE = 0.30

_TRACKING_PARAMS = frozenset(
    {
        "gclid",
        "fbclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "referrer",
        "source",
        "tag",
        "aff",
        "affid",
        "aff_id",
        "affiliate",
        "campaign",
        "campaignid",
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "_ga",
        "_gl",
    }
)
_STOP_WORDS = frozenset(
    {"a", "an", "and", "the", "for", "with", "of", "in", "on", "to", "by", "new", "free", "sale"}
)
_PUNCTUATION = re.compile(r"[^a-z0-9\s-]")
_WHITESPACE = re.compile(r"\s+")


class IdentityError(ValueError):
    """A record whose identity fields cannot be read at all."""


def normalise_gtin(raw: str | None) -> str | None:
    """Return a check-digit-valid GTIN padded to 14 digits, or ``None``.

    A rejected check digit is not repaired and not guessed: the offer simply has no GTIN, which
    keeps it out of the strong-identity group and inside the honest-uncertainty count.
    """
    if not raw:
        return None
    digits = re.sub(r"[^0-9]", "", raw)
    if len(digits) not in (8, 12, 13, 14):
        return None
    body = digits[:-1]
    check = int(digits[-1])
    total = 0
    for position, character in enumerate(reversed(body)):
        weight = 3 if position % 2 == 0 else 1
        total += int(character) * weight
    expected = (10 - total % 10) % 10
    if expected != check:
        return None
    return digits.zfill(14)


def gtin_is_valid(raw: str | None) -> bool:
    return normalise_gtin(raw) is not None


def canonical_url(raw: str) -> str:
    """A stable key for a URL: no tracking, no fragment, sorted query, no trailing slash."""
    parts = urlsplit(raw.strip())
    host = parts.hostname.lower() if parts.hostname else ""
    if host.startswith("www."):
        host = host[4:]
    port = parts.port
    netloc = host if port in (None, 80, 443) else f"{host}:{port}"
    path = _WHITESPACE.sub("", unquote(parts.path)) or "/"
    path = re.sub(r"/{2,}", "/", path)
    if len(path) > 1:
        path = path.rstrip("/")
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS and not key.lower().startswith("utm_")
    ]
    query.sort()
    return urlunsplit((parts.scheme.lower() or "https", netloc, path, urlencode(query), ""))


def _words(text: str) -> tuple[str, ...]:
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    cleaned = _PUNCTUATION.sub(" ", folded)
    return tuple(word for word in _WHITESPACE.split(cleaned) if word and word not in _STOP_WORDS)


def _singular(word: str) -> str:
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _key(text: str | None) -> str:
    if not text:
        return ""
    words = tuple(_singular(word) for word in _words(text))
    return " ".join(words)


def _title_tokens(record: OfferRecord) -> frozenset[str]:
    return frozenset(_singular(word) for word in _words(record.title))


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass(frozen=True)
class NormalisedOffer:
    """One record after identity normalisation, with the reason for its confidence."""

    record: OfferRecord
    gtin: str | None
    mpn: str | None
    brand_key: str
    model_key: str
    colour: str | None
    size: str | None
    identity_key: str
    identity_confidence: float
    identity_basis: str
    issues: tuple[str, ...] = ()

    @property
    def variant_signature(self) -> tuple[str, str]:
        return (self.colour or "", self.size or "")

    @property
    def source_id(self) -> str:
        return self.record.source_id


@dataclass(frozen=True)
class DuplicateGroup:
    """One identity, every listing of it, and the weakest basis that held it together."""

    identity_key: str
    basis: str
    confidence: float
    offers: tuple[NormalisedOffer, ...]

    @property
    def representative(self) -> NormalisedOffer:
        """The freshest listing; ties broken by source then record id, never by price."""
        return sorted(
            self.offers,
            key=lambda offer: (
                -offer.record.observed_at.timestamp(),
                offer.source_id,
                offer.record.record_id,
            ),
        )[0]

    @property
    def sources(self) -> tuple[str, ...]:
        return tuple(sorted({offer.source_id for offer in self.offers}))

    @property
    def duplicate_count(self) -> int:
        return len(self.offers) - 1


@dataclass(frozen=True)
class DedupeResult:
    records_seen: int
    groups: tuple[DuplicateGroup, ...]
    conflicts: tuple[str, ...]
    by_basis: Mapping[str, int]

    @property
    def duplicates(self) -> int:
        return self.records_seen - len(self.groups)

    @property
    def duplicate_rate(self) -> float:
        return self.duplicates / self.records_seen if self.records_seen else 0.0

    def representatives(self) -> tuple[NormalisedOffer, ...]:
        return tuple(group.representative for group in self.groups)

    def market_count(self) -> int:
        """Distinct variants: the number a duplicate listing is not allowed to change."""
        return len(self.groups)


def normalise_record(record: OfferRecord) -> NormalisedOffer:
    gtin = normalise_gtin(record.gtin)
    mpn = re.sub(r"\s+", "", record.mpn).upper() if record.mpn else None
    brand = _key(record.brand)
    model = _key(record.title)
    colour = _key(record.colour) or None
    size = _key(record.size) or None
    issues: list[str] = []
    if record.gtin and gtin is None:
        issues.append("gtin_check_digit_rejected")
    if not brand:
        issues.append("no_brand")
    if gtin:
        identity_key, confidence, basis = f"gtin:{gtin}", STRONG_BASIS["gtin"], "gtin"
    elif brand and mpn:
        identity_key, confidence, basis = f"mpn:{brand}|{mpn}", STRONG_BASIS["mpn_brand"], "mpn_brand"
    elif model:
        identity_key = f"model:{brand}|{model}|{colour or '?'}|{size or '?'}"
        confidence, basis = WEAK_CONFIDENCE, "weak_title"
    else:  # pragma: no cover - OfferRecord rejects a blank title, kept for total functions
        raise IdentityError(f"record {record.record_id!r} has no identity fields")
    if brand and not gtin and not mpn and model:
        confidence, basis = STRONG_BASIS["brand_model_variant"], "brand_model_variant"
    return NormalisedOffer(
        record=record,
        gtin=gtin,
        mpn=mpn,
        brand_key=brand,
        model_key=model,
        colour=colour,
        size=size,
        identity_key=identity_key,
        identity_confidence=confidence,
        identity_basis=basis,
        issues=tuple(issues),
    )


def _variant_compatible(left: NormalisedOffer, right: NormalisedOffer) -> bool:
    pairs = ((left.colour, right.colour), (left.size, right.size))
    return all(not (a and b and a != b) for a, b in pairs)


def _pair_match(left: NormalisedOffer, right: NormalisedOffer) -> tuple[str, float] | None:
    """The evidence that two records are one variant, or ``None``."""
    if not _variant_compatible(left, right):
        return None
    if left.gtin and left.gtin == right.gtin:
        return "gtin", STRONG_BASIS["gtin"]
    if left.mpn and left.mpn == right.mpn and left.brand_key and left.brand_key == right.brand_key:
        return "mpn_brand", STRONG_BASIS["mpn_brand"]
    if canonical_url(left.record.url) == canonical_url(right.record.url):
        return "url", STRONG_BASIS["url"]
    if left.brand_key and left.brand_key == right.brand_key:
        similarity = jaccard(_title_tokens(left.record), _title_tokens(right.record))
        if similarity >= 0.65 and left.variant_signature == right.variant_signature:
            return "brand_model_variant", STRONG_BASIS["brand_model_variant"]
    return None


class _Union:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, item: int) -> int:
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: int, right: int) -> None:
        self.parent[self.find(right)] = self.find(left)


_BASIS_RANK = {"gtin": 0, "mpn_brand": 1, "url": 2, "brand_model_variant": 3, "weak_title": 4}


def _best_key(offers: list[NormalisedOffer]) -> str:
    def rank(offer: NormalisedOffer) -> tuple[int, str]:
        return (_BASIS_RANK.get(offer.identity_basis, 9), offer.identity_key)

    return min(offers, key=rank).identity_key


def dedupe(records: Iterable[OfferRecord]) -> DedupeResult:
    offers = [normalise_record(record) for record in records]
    union = _Union(len(offers))
    bases: dict[tuple[int, int], str] = {}
    conflicts: list[str] = []

    def bucket(key_of: Callable[[NormalisedOffer], object | None]) -> dict[object, list[int]]:
        built: dict[object, list[int]] = {}
        for index, offer in enumerate(offers):
            key = key_of(offer)
            if key:
                built.setdefault(key, []).append(index)
        return built

    def link(groups: Mapping[object, list[int]], name: str) -> None:
        for members in groups.values():
            for position, i in enumerate(members):
                for j in members[position + 1 :]:
                    matched = _pair_match(offers[i], offers[j])
                    if matched is None:
                        continue
                    basis, _confidence = matched
                    if basis != name:
                        continue
                    union.union(i, j)
                    bases[(i, j)] = basis

    link(bucket(lambda offer: f"gtin:{offer.gtin}" if offer.gtin else None), "gtin")
    link(
        bucket(
            lambda offer: f"{offer.brand_key}|{offer.mpn}"
            if offer.brand_key and offer.mpn
            else None
        ),
        "mpn_brand",
    )
    link(bucket(lambda offer: canonical_url(offer.record.url)), "url")
    link(
        bucket(
            lambda offer: (offer.brand_key, offer.variant_signature)
            if offer.brand_key
            else None
        ),
        "brand_model_variant",
    )
    for members in bucket(lambda offer: f"gtin:{offer.gtin}" if offer.gtin else None).values():
        for position, i in enumerate(members):
            for j in members[position + 1 :]:
                if not _variant_compatible(offers[i], offers[j]):
                    conflicts.append(
                        f"gtin {offers[i].gtin} listed with conflicting variant "
                        f"({offers[i].record.size!r}/{offers[i].record.colour!r} vs "
                        f"{offers[j].record.size!r}/{offers[j].record.colour!r})"
                    )

    clusters: dict[int, list[int]] = {}
    for index in range(len(offers)):
        clusters.setdefault(union.find(index), []).append(index)
    groups: list[DuplicateGroup] = []
    by_basis: dict[str, int] = {}
    for members in clusters.values():
        member_set = set(members)
        pair_bases = [
            (STRONG_BASIS[basis], basis)
            for (i, j), basis in bases.items()
            if i in member_set and j in member_set
        ]
        if pair_bases:
            confidence, basis = min(pair_bases)
        else:
            only = offers[members[0]]
            confidence, basis = only.identity_confidence, only.identity_basis
        by_basis[basis] = by_basis.get(basis, 0) + 1
        groups.append(
            DuplicateGroup(
                identity_key=_best_key([offers[index] for index in members]),
                basis=basis,
                confidence=confidence,
                offers=tuple(offers[index] for index in members),
            )
        )
    groups.sort(key=lambda group: group.identity_key)
    return DedupeResult(
        records_seen=len(offers),
        groups=tuple(groups),
        conflicts=tuple(conflicts),
        by_basis=by_basis,
    )



def market_count(records: Iterable[OfferRecord]) -> int:
    """Distinct variants in a record set; a duplicate listing cannot move this number (AC-04)."""
    return dedupe(records).market_count()
