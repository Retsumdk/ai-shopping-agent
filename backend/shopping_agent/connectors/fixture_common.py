"""Shared machinery for the fixture connectors: the clock, the rate-limit guard, request accounting.

The three fixtures are deliberately awkward in the ways real sources are awkward — they page
differently, one of them drops a request the first time, one of them only knows an attribute on the
detail page — so that certification exercises the contract rather than a happy path. What they share
is here: one monotonic clock, one rate-limit guard that *refuses* instead of silently sleeping (the
caller decides how to back off), and a request counter the PoC report prices.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .base import CapabilityManifest, ConnectorDisabled, RateLimited, SchemaDrift

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "data" / "fixtures"


class FixtureSource:
    """Clock, throttle and accounting for a source that answers from frozen captures."""

    def __init__(
        self,
        manifest: CapabilityManifest,
        *,
        fixtures_root: Path | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._manifest = manifest
        self._root = fixtures_root or FIXTURE_ROOT
        self._clock = clock
        self._last_request_at: float | None = None
        self._closed = False
        self.requests = 0
        self.retries_refused = 0

    @property
    def manifest(self) -> CapabilityManifest:
        return self._manifest

    def close(self) -> None:
        self._closed = True

    def _request(self) -> str:
        """Book one request against the source, or refuse it the way the source would."""
        if self._closed:
            raise ConnectorDisabled(f"{self._manifest.source_id} is closed")
        interval_s = self._manifest.rate_limit.min_interval_ms / 1000
        now = self._clock()
        if self._last_request_at is not None:
            elapsed = now - self._last_request_at
            if elapsed + 1e-9 < interval_s:
                self.retries_refused += 1
                wait_ms = max(1, math.ceil((interval_s - elapsed) * 1000))
                raise RateLimited(retry_after_ms=wait_ms)
        self._last_request_at = now
        self.requests += 1
        return f"{self._manifest.source_id}-req-{self.requests:04d}"

    def _read_json(self, relative: str) -> dict[str, Any]:
        path = self._root / relative
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:  # pragma: no cover - packaging failure
            raise SchemaDrift(f"fixture capture missing: {relative}") from exc
        if not isinstance(payload, dict):
            raise SchemaDrift(f"fixture capture is not an object: {relative}")
        return payload

    def _read_text(self, relative: str) -> str:
        path = self._root / relative
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError as exc:  # pragma: no cover - packaging failure
            raise SchemaDrift(f"fixture capture missing: {relative}") from exc


def lead_days(payload: Any, field: str = "delivery_days") -> int | None:
    """A lead time the source stated, in whole days — or a drift error, never a rounded guess."""
    if payload is None:
        return None
    if isinstance(payload, bool) or not isinstance(payload, int | str):
        raise SchemaDrift(f"{field} is not a whole number of days: {payload!r}")
    try:
        value = int(str(payload).strip())
    except ValueError as exc:
        raise SchemaDrift(f"{field} is not a whole number of days: {payload!r}") from exc
    if value < 0 or value > 120:
        raise SchemaDrift(f"{field} is outside 0..120 days: {value}")
    return value


__all__ = ["FIXTURE_ROOT", "FixtureSource", "lead_days"]
