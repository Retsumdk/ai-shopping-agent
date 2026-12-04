"""The one flat-file reader this project uses for `key: value` config.

Deliberately not a YAML library: it reads a single level of ``key: value`` and refuses indentation
and list items outright, so an edit cannot quietly become a structure the loader only half reads.
The playbook loader grew this first; config files share it so there is one answer to "what does
this file mean".
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path


class FlatError(ValueError):
    """A flat config file this reader refuses to interpret."""


def read_flat(path: Path | str) -> dict[str, str]:
    """Read every ``key: value`` line once, in file order. A repeated key is an error."""
    return dict(pairs(path))


def pairs(path: Path | str) -> Iterator[tuple[str, str]]:
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise FlatError(f"{source}: config file not found") from exc
    seen: set[str] = set()
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[:1] in (" ", "\t") or stripped.startswith("- "):
            raise FlatError(f"{source}: line {number}: nested YAML is not read by this loader")
        key, separator, value = stripped.partition(":")
        if not separator:
            raise FlatError(f"{source}: line {number}: expected 'key: value', got {line!r}")
        name = key.strip()
        if name in seen:
            raise FlatError(f"{source}: line {number}: {name!r} is stated twice")
        seen.add(name)
        yield name, value.strip()
