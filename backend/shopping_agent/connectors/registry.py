"""The enable / degrade / disable switch (DOC-03 connector lifecycle).

A source earns its place by passing certification, and it loses it the moment
the numbers move: a field distribution canary fires, an error rate climbs, a
rights entry is withdrawn. Degraded is not the same as disabled - a degraded
source still answers, but every claim derived from it must be labelled with the
degradation (AC-05), so coverage must never be inflated by pretending it is
healthy. Disabled is louder: the connector refuses to answer at all rather than
returning a half-empty page that would read as "the market has nothing".
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from shopping_agent.models.money import ensure_aware, utcnow

from .base import CapabilityManifest, Connector, ConnectorDisabled


class ConnectorState(StrEnum):
    ENABLED = "enabled"
    DEGRADED = "degraded"
    DISABLED = "disabled"


@dataclass
class SourceStatus:
    """What the registry knows about one source right now."""

    source_id: str
    state: ConnectorState = ConnectorState.ENABLED
    reason: str | None = None
    changed_at: datetime = field(default_factory=utcnow)

    def __post_init__(self) -> None:
        self.changed_at = ensure_aware(self.changed_at)


class ConnectorRegistry:
    """Holds the connectors this deployment may use, and whether it may use them."""

    def __init__(self) -> None:
        self._connectors: dict[str, Connector] = {}
        self._status: dict[str, SourceStatus] = {}

    def register(self, connector: Connector) -> SourceStatus:
        source_id = connector.manifest.source_id
        if source_id in self._connectors:
            raise ValueError(f"source already registered: {source_id}")
        self._connectors[source_id] = connector
        status = SourceStatus(source_id=source_id)
        self._status[source_id] = status
        return status

    def source_ids(self) -> list[str]:
        return sorted(self._connectors)

    def status(self, source_id: str) -> SourceStatus:
        return self._status[source_id]

    def manifest(self, source_id: str) -> CapabilityManifest:
        return self._connectors[source_id].manifest

    def get(self, source_id: str) -> Connector:
        """Return the connector, refusing a disabled source."""
        status = self._status[source_id]
        if status.state is ConnectorState.DISABLED:
            raise ConnectorDisabled(
                f"{source_id} is disabled: {status.reason or 'no reason recorded'}"
            )
        return self._connectors[source_id]

    def enabled(self) -> list[str]:
        return [
            source_id
            for source_id in self.source_ids()
            if self._status[source_id].state is not ConnectorState.DISABLED
        ]

    def healthy(self) -> list[str]:
        """Sources that answer without a degradation label."""
        return [
            source_id
            for source_id in self.source_ids()
            if self._status[source_id].state is ConnectorState.ENABLED
        ]

    def degrade(self, source_id: str, reason: str) -> SourceStatus:
        return self._move(source_id, ConnectorState.DEGRADED, reason)

    def disable(self, source_id: str, reason: str) -> SourceStatus:
        return self._move(source_id, ConnectorState.DISABLED, reason)

    def enable(self, source_id: str) -> SourceStatus:
        return self._move(source_id, ConnectorState.ENABLED, None)

    def _move(self, source_id: str, state: ConnectorState, reason: str | None) -> SourceStatus:
        if source_id not in self._connectors:
            raise KeyError(f"unknown source: {source_id}")
        if state is not ConnectorState.ENABLED and not reason:
            raise ValueError("degradaing or disabling a source needs a reason")
        status = SourceStatus(source_id=source_id, state=state, reason=reason)
        self._status[source_id] = status
        return status

    def __iter__(self) -> Iterator[tuple[str, Connector]]:
        for source_id in self.source_ids():
            yield source_id, self._connectors[source_id]
