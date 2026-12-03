"""Colour names, aliases and families (D-35: a label is never dropped to re-derive a field).

Two jobs, kept apart on purpose:

* **family** — the coarse bucket used for filters and for "is this the same colour"
  checks in dedupe (charcoal and grey are both ``grey``);
* **canonical name** — the exact word, kept so a product page still says *charcoal*
  rather than *grey*.

A multi-colour string ("black/white", "navy and cream") becomes its parts, in the
order the source wrote them; a hyphenated single colour ("off-white", "blue-grey")
is looked up whole first, so it is never split into two colours it is not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FAMILIES = (
    "black",
    "white",
    "grey",
    "beige",
    "brown",
    "red",
    "pink",
    "orange",
    "yellow",
    "green",
    "blue",
    "purple",
    "metallic",
    "multi",
    "other",
)

# canonical name -> (family, hex or None). Hex is the display swatch, not a measurement.
_NAMES: dict[str, tuple[str, str | None]] = {
    "black": ("black", "#111111"),
    "jet": ("black", "#0b0b0b"),
    "ebony": ("black", "#262626"),
    "white": ("white", "#ffffff"),
    "ivory": ("white", "#f5f0e1"),
    "cream": ("white", "#f2e8d5"),
    "off-white": ("white", "#faf7f0"),
    "offwhite": ("white", "#faf7f0"),
    "ecru": ("white", "#efe6d5"),
    "pearl": ("white", "#eae6df"),
    "grey": ("grey", "#8a8a8a"),
    "gray": ("grey", "#8a8a8a"),
    "charcoal": ("grey", "#36454f"),
    "slate": ("grey", "#6f7477"),
    "graphite": ("grey", "#41424c"),
    "silver": ("metallic", "#c0c0c0"),
    "smoke": ("grey", "#9a9a9a"),
    "stone": ("beige", "#c2b8a3"),
    "beige": ("beige", "#d8c3a5"),
    "sand": ("beige", "#dcc7a1"),
    "camel": ("beige", "#c19a6b"),
    "taupe": ("beige", "#8b7d6b"),
    "khaki": ("beige", "#bdb76b"),
    "nude": ("beige", "#e3c7b8"),
    "brown": ("brown", "#6b4a2f"),
    "chocolate": ("brown", "#4e342e"),
    "tan": ("brown", "#c8a27a"),
    "cognac": ("brown", "#9a463d"),
    "caramel": ("brown", "#c68e17"),
    "chestnut": ("brown", "#954535"),
    "espresso": ("brown", "#3c2415"),
    "burgundy": ("red", "#5e1224"),
    "maroon": ("red", "#7b1f2b"),
    "wine": ("red", "#722f37"),
    "red": ("red", "#c62828"),
    "crimson": ("red", "#b3122f"),
    "scarlet": ("red", "#d7263d"),
    "orange": ("orange", "#e8710a"),
    "rust": ("orange", "#b7410e"),
    "terracotta": ("orange", "#c1663f"),
    "coral": ("orange", "#ff7f50"),
    "yellow": ("yellow", "#f2c200"),
    "mustard": ("yellow", "#d4a017"),
    "gold": ("metallic", "#c9a227"),
    "pink": ("pink", "#e88fa8"),
    "rose": ("pink", "#d98b95"),
    "blush": ("pink", "#e8c4c8"),
    "fuchsia": ("pink", "#c2185b"),
    "magenta": ("pink", "#bf0a8b"),
    "green": ("green", "#2e7d32"),
    "olive": ("green", "#6b7a29"),
    "sage": ("green", "#9caf88"),
    "forest": ("green", "#1f3d2b"),
    "emerald": ("green", "#0f6b4f"),
    "mint": ("green", "#a8d5ba"),
    "teal": ("green", "#0f6b6b"),
    "blue": ("blue", "#1e5aa8"),
    "navy": ("blue", "#1b2a4a"),
    "cobalt": ("blue", "#0f52ba"),
    "sky": ("blue", "#87ceeb"),
    "royal": ("blue", "#2a52be"),
    "denim": ("blue", "#3b5f8a"),
    "purple": ("purple", "#6a3d9a"),
    "plum": ("purple", "#6e2b4f"),
    "lilac": ("purple", "#c8a2c8"),
    "lavender": ("purple", "#b7a6d1"),
    "violet": ("purple", "#7f3fbf"),
    "bronze": ("metallic", "#a97142"),
    "copper": ("metallic", "#b87333"),
    "brass": ("metallic", "#b5a642"),
    "pewter": ("metallic", "#899499"),
    "clear": ("other", None),
    "transparent": ("other", None),
    "natural": ("other", None),
    "multi": ("multi", None),
    "multicolour": ("multi", None),
    "multicolor": ("multi", None),
    "rainbow": ("multi", None),
    "print": ("multi", None),
    "printed": ("multi", None),
    "animal print": ("multi", None),
    "leopard": ("multi", None),
    "zebra": ("multi", None),
    "floral": ("multi", None),
    "striped": ("multi", None),
    "checked": ("multi", None),
}

_ALIASES: dict[str, str] = {
    "blk": "black",
    "wht": "white",
    "wite": "white",
    "gry": "grey",
    "dk grey": "charcoal",
    "dark grey": "charcoal",
    "dark gray": "charcoal",
    "light grey": "grey",
    "light gray": "grey",
    "heather grey": "grey",
    "heather gray": "grey",
    "dove": "grey",
    "merlot": "burgundy",
    "bordeaux": "burgundy",
    "oxblood": "burgundy",
    "cherry": "red",
    "tomato": "red",
    "burnt orange": "rust",
    "ochre": "mustard",
    "pale yellow": "yellow",
    "butter": "yellow",
    "baby pink": "blush",
    "hot pink": "fuchsia",
    "pale pink": "blush",
    "army green": "olive",
    "khaki green": "olive",
    "bottle green": "forest",
    "hunter green": "forest",
    "sea green": "sage",
    "turquoise": "teal",
    "aqua": "teal",
    "midnight blue": "navy",
    "dark blue": "navy",
    "light blue": "sky",
    "baby blue": "sky",
    "powder blue": "sky",
    "stone grey": "stone",
    "stone gray": "stone",
    "greige": "taupe",
    "mocha": "brown",
    "coffee": "brown",
    "dark brown": "chocolate",
    "light brown": "tan",
    "deep red": "burgundy",
    "bright red": "red",
    "off white": "off-white",
    "bone": "ivory",
    "vanilla": "cream",
    "champagne": "beige",
    "nude beige": "nude",
    "gunmetal": "graphite",
    "metallic silver": "silver",
    "metallic gold": "gold",
    "black leather": "black",
    "brown leather": "brown",
}


@dataclass(frozen=True)
class Colour:
    """One colour as read: the exact name, its family, a swatch, and how sure the read is."""

    name: str
    family: str
    hex: str | None
    confidence: float
    raw: str = ""
    parts: tuple[Colour, ...] = ()

    @property
    def is_multi(self) -> bool:
        return len(self.parts) > 1


def _lookup(text: str) -> tuple[str, str, str | None] | None:
    key = " ".join(text.strip().lower().replace("_", " ").replace("-", " ").split())
    if key in _ALIASES:
        canonical = _ALIASES[key]
        family, swatch = _NAMES[canonical]
        return canonical, family, swatch
    hyphenless = key.replace(" ", "-")
    if hyphenless in _NAMES:
        family, swatch = _NAMES[hyphenless]
        return hyphenless, family, swatch
    if key in _NAMES:
        family, swatch = _NAMES[key]
        return key, family, swatch
    return None


_SPLIT = re.compile(r"\s*(?:/|&|\+|\band\b|\bwith\b)\s*", re.IGNORECASE)


def normalise_colour(text: str | None) -> Colour | None:
    """Read one colour string. Unknown words return ``None``; they are never forced into a family."""
    raw = (text or "").strip()
    if not raw:
        return None
    whole = _lookup(raw)
    if whole is not None:
        canonical, family, swatch = whole
        return Colour(name=canonical, family=family, hex=swatch, confidence=0.95, raw=raw)
    pieces = [piece for piece in _SPLIT.split(raw) if piece.strip()]
    read: list[Colour] = []
    for piece in pieces:
        found = _lookup(piece)
        if found is None:
            read = []
            break
        canonical, family, swatch = found
        read.append(Colour(name=canonical, family=family, hex=swatch, confidence=0.9, raw=piece.strip()))
    if len(read) > 1:
        families = {part.family for part in read}
        return Colour(
            name="/".join(part.name for part in read),
            family=families.pop() if len(families) == 1 else "multi",
            hex=None,
            confidence=0.85,
            raw=raw,
            parts=tuple(read),
        )
    if len(read) == 1:
        return Colour(name=read[0].name, family=read[0].family, hex=read[0].hex, confidence=0.8, raw=raw)
    return None


def colour_family(text: str | None) -> str | None:
    colour = normalise_colour(text)
    return colour.family if colour else None


def equivalent(left: Colour | None, right: Colour | None) -> bool:
    """True when two colours name the same thing: same canonical name, or a shared swatch."""
    if left is None or right is None:
        return False
    if left.name == right.name:
        return True
    if left.hex is not None and left.hex == right.hex:
        return True
    if left.is_multi and right.is_multi:
        return {part.name for part in left.parts} == {part.name for part in right.parts}
    return False


def in_family(colour: Colour | None, family: str) -> bool:
    return colour is not None and colour.family == family
