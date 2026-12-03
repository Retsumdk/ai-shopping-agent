"""Gate thresholds and query lists, read without adding a YAML dependency.

The files we ship are a flat two-level map (``section:`` then ``key: number``) and that is all this
parser accepts: anything deeper raises, so a future edit cannot quietly become a config the code
misreads. Numbers parse as int/float; everything else stays a string.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

POC_ROOT = Path(__file__).resolve().parents[1] / "data" / "fixtures" / "golden"
DEFAULT_GATES = Path(__file__).resolve().parent / "gates.yaml"


class ConfigError(ValueError):
    """A gates or queries file the kit refuses to guess at."""


def _scalar(text: str) -> Any:
    raw = text.split(" #", 1)[0].strip()
    if raw == "":
        raise ConfigError("empty value")
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def parse_map(text: str) -> dict[str, dict[str, Any]]:
    """Parse the flat two-level subset: sections of scalar keys. Deeper nesting raises."""
    sections: dict[str, dict[str, Any]] = {}
    current: str | None = None
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indented = line[:1] in (" ", "\t")
        if not indented:
            if not stripped.endswith(":"):
                raise ConfigError(f"line {number}: a top-level entry must end with ':': {line!r}")
            current = stripped[:-1].strip()
            if not current:
                raise ConfigError(f"line {number}: a section with no name")
            sections[current] = {}
            continue
        if current is None:
            raise ConfigError(f"line {number}: indented key before any section")
        if ":" not in stripped:
            raise ConfigError(f"line {number}: expected 'key: value', got {line!r}")
        if stripped.endswith(":"):
            raise ConfigError(f"line {number}: three levels deep; the kit only reads two")
        key, _, value = stripped.partition(":")
        sections[current][key.strip()] = _scalar(value)
    if not sections:
        raise ConfigError("file declares no sections")
    return sections


def _need(section: dict[str, Any], key: str, source: Path) -> float:
    if key not in section:
        raise ConfigError(f"{source}: missing {key!r}")
    value = section[key]
    if not isinstance(value, int | float):
        raise ConfigError(f"{source}: {key!r} must be a number, got {value!r}")
    return float(value)


@dataclass(frozen=True)
class AccessGate:
    min_offers_per_query: int
    max_error_rate: float


@dataclass(frozen=True)
class QualityGate:
    min_field_coverage: float
    min_identity_rate: float
    max_duplicate_rate: float


@dataclass(frozen=True)
class FreshnessGate:
    min_fresh_rate: float


@dataclass(frozen=True)
class Gates:
    access: AccessGate
    quality: QualityGate
    freshness: FreshnessGate


def load_gates(path: Path | str = DEFAULT_GATES) -> Gates:
    source = Path(path)
    parsed = parse_map(source.read_text(encoding="utf-8"))
    for name in ("a1_access", "a2_quality", "a3_freshness"):
        if name not in parsed:
            raise ConfigError(f"{source}: needs a {name} section")
    access = parsed["a1_access"]
    quality = parsed["a2_quality"]
    freshness = parsed["a3_freshness"]
    return Gates(
        access=AccessGate(
            min_offers_per_query=int(_need(access, "min_offers_per_query", source)),
            max_error_rate=_need(access, "max_error_rate", source),
        ),
        quality=QualityGate(
            min_field_coverage=_need(quality, "min_field_coverage", source),
            min_identity_rate=_need(quality, "min_identity_rate", source),
            max_duplicate_rate=_need(quality, "max_duplicate_rate", source),
        ),
        freshness=FreshnessGate(min_fresh_rate=_need(freshness, "min_fresh_rate", source)),
    )


def load_queries(path: Path | str | None = None) -> dict[str, str]:
    """``label: query text`` pairs from the ``queries:`` section; the label names the report row."""
    source = Path(path) if path is not None else POC_ROOT / "poc_queries.yaml"
    if not source.exists():
        raise ConfigError(f"no query list at {source}")
    parsed = parse_map(source.read_text(encoding="utf-8"))
    section = parsed.get("queries")
    if not section:
        raise ConfigError(f"{source}: needs a 'queries:' section with one 'label: query text' per row")
    for label, value in section.items():
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"{source}: query {label!r} must be text")
    return {label: str(value) for label, value in section.items()}


__all__ = [
    "AccessGate",
    "ConfigError",
    "DEFAULT_GATES",
    "FreshnessGate",
    "Gates",
    "POC_ROOT",
    "QualityGate",
    "load_gates",
    "load_queries",
    "parse_map",
]
