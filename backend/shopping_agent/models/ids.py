"""Sortable, prefixed identifiers.

Every entity id carries the table it belongs to (``prd_``, ``ofr_`` …) so a bare id
in a log line is unambiguous, and is prefixed with its creation time in
milliseconds so sorting by id sorts by age.
"""

from __future__ import annotations

import secrets
import time

ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"  # Crockford base32, lower-case
TIME_CHARS = 10
RANDOM_CHARS = 12

PREFIXES: dict[str, str] = {
    "user": "usr",
    "passport_fact": "psp",
    "mission": "msn",
    "requirement_version": "rqv",
    "product": "prd",
    "variant": "var",
    "offer": "ofr",
    "fulfillment": "ful",
    "observation": "obs",
    "claim": "clm",
    "rank_result": "rnk",
    "handoff": "hnd",
}


def _encode(value: int, width: int) -> str:
    chars = []
    for _ in range(width):
        chars.append(ALPHABET[value & 31])
        value >>= 5
    return "".join(reversed(chars))


def new_id(kind: str, *, now_ms: int | None = None) -> str:
    """Return a new id for ``kind`` (a key of :data:`PREFIXES`)."""
    try:
        prefix = PREFIXES[kind]
    except KeyError:  # pragma: no cover - programming error
        raise ValueError(f"unknown entity kind: {kind!r}") from None
    stamp = int(time.time() * 1000) if now_ms is None else now_ms
    if stamp < 0 or stamp >= 1 << (5 * TIME_CHARS):
        raise ValueError("timestamp out of range for a 10-character id stamp")
    return f"{prefix}_{_encode(stamp, TIME_CHARS)}{_encode(secrets.randbits(60), RANDOM_CHARS)}"


def id_prefix(identifier: str) -> str:
    """Return the three-letter prefix of ``identifier`` (``""`` if malformed)."""
    head, sep, _ = identifier.partition("_")
    return head if sep else ""
