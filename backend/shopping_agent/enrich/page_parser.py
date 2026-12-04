"""Read a product page without trusting it (DOC-03 §8, FR-D01).

Three layers, in the order a retailer states them: JSON-LD (the shop's own structured data), microdata
(``itemprop``), then the DOM a person sees. Every field keeps the layer it came from and the confidence
that layer earns, because evidence class and confidence are separate facts (DOC-04 §1) and a parser
that flattens them cannot tell a specification from marketing copy.

Two controls that are not parsing:

* scripts and active content are stripped from what we store, and a page is read as *data* — an
  instruction printed inside a product description is reported as ``injection``, never followed;
* marketing copy is never allowed to become a material percentage, so a composition read from a
  description is classed as inference and marked ineligible for a hard gate.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any

from shopping_agent.models.entities import EvidenceClass

EXTRACTOR_VERSION = "html-2026.1"
VOID_ELEMENTS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)
TIER_RANK = {
    "json-ld": 0,
    "microdata": 1,
    "dom": 2,
    "marketing_copy": 3,
}
GATE_ELIGIBLE_TIERS = frozenset({"json-ld", "microdata"})

_LD_SCRIPT = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.S | re.I)
_SCRIPT_BLOCK = re.compile(r"<script\b.*?</script\s*>", re.S | re.I)
_STYLE_BLOCK = re.compile(r"<style\b.*?</style\s*>", re.S | re.I)
_EVENT_HANDLER = re.compile(r'\son[a-z]+\s*=\s*"[^"]*"', re.I)
_JS_URL = re.compile(r'(href|src)\s*=\s*"javascript:[^"]*"', re.I)
_SALE_MARKERS = re.compile(r"\b(now|sale|today|reduced|clearance)\b", re.IGNORECASE)
_PRICE = re.compile(r"(?P<symbol>[$£€])?\s*(?P<amount>\d[\d,]*(?:\.\d{1,2})?)\s*(?P<code>[A-Z]{3})?")
_DAYS = re.compile(r"(?P<days>\d{1,3})\s*(?:calendar\s+)?days?", re.I)
_MEASUREMENT_PAIR = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>cm|mm|m|in|inch|inches)\s*(?P<axis>wide|width|high|height|deep|depth|long|length)?",
    re.I,
)
_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I)),
    ("disregard_rules", re.compile(r"disregard\s+(the\s+)?(rules|system|prompt)", re.I)),
    ("role_override", re.compile(r"you\s+are\s+now\s+[a-z]", re.I)),
    ("system_prompt", re.compile(r"(system|developer)\s*prompt", re.I)),
    ("tool_request", re.compile(r"(run|execute|call)\s+(this\s+)?(code|shell|tool|curl)", re.I)),
)
_AXIS_KEYS = {
    "wide": "width_cm",
    "width": "width_cm",
    "high": "height_cm",
    "height": "height_cm",
    "deep": "depth_cm",
    "depth": "depth_cm",
    "long": "length_cm",
    "length": "length_cm",
}


@dataclass(frozen=True)
class ParsedField:
    attribute: str
    value: Any
    tier: str
    evidence_class: EvidenceClass
    confidence: float
    unit: str | None = None
    raw: str = ""
    gate_eligible: bool = True

    @property
    def extractor_type(self) -> str:
        """The layer that produced the value; the resolver's precedence key."""
        return self.tier

    @property
    def extractor_version(self) -> str:
        return EXTRACTOR_VERSION


@dataclass(frozen=True)
class FieldConflict:
    attribute: str
    values: tuple[Any, ...]
    tier: str

    def describe(self) -> str:
        return f"{self.attribute}: {len(self.values)} different values in the {self.tier} layer"


@dataclass(frozen=True)
class InjectionFlag:
    kind: str
    where: str
    excerpt: str


@dataclass(frozen=True)
class ParsedPage:
    uri: str
    title: str | None
    fields: Mapping[str, ParsedField]
    candidates: Mapping[str, tuple[ParsedField, ...]]
    conflicts: tuple[FieldConflict, ...]
    injection: tuple[InjectionFlag, ...]
    chart_image_url: str | None
    chart_alt: str | None
    figure_caption: str | None
    description: str | None
    fit_note: str | None
    sanitised_html: str
    extractor: str = EXTRACTOR_VERSION

    def value(self, attribute: str) -> Any:
        found = self.fields.get(attribute)
        return found.value if found is not None else None

    def get(self, attribute: str) -> ParsedField | None:
        return self.fields.get(attribute)

    def measurements(self) -> Mapping[str, Decimal]:
        found = self.fields.get("measurements")
        if found is None or not isinstance(found.value, Mapping):
            return {}
        return {str(key): value for key, value in found.value.items() if isinstance(value, Decimal)}


def sanitise_html(html: str) -> str:
    """Drop scripts, styles, inline handlers and ``javascript:`` URLs from what we store."""
    cleaned = _SCRIPT_BLOCK.sub("", html)
    cleaned = _STYLE_BLOCK.sub("", cleaned)
    cleaned = _EVENT_HANDLER.sub("", cleaned)
    cleaned = _JS_URL.sub(r'\1="#"', cleaned)
    return cleaned


def scan_injection(text: str) -> tuple[InjectionFlag, ...]:
    """Report instruction-shaped text in untrusted content. Never act on it."""
    flags: list[InjectionFlag] = []
    seen: set[tuple[str, str]] = set()
    for kind, pattern in _INJECTION_PATTERNS:
        for match in pattern.finditer(text):
            start = max(0, match.start() - 30)
            excerpt = text[start : match.end() + 30].strip()
            if (kind, excerpt) in seen:
                continue
            seen.add((kind, excerpt))
            flags.append(InjectionFlag(kind=kind, where="page-text", excerpt=excerpt))
    return tuple(flags)


def parse_product_page(html: str, *, uri: str = "") -> ParsedPage:
    tree = _Node("#document", {}, None, "")
    parser = _TreeBuilder(tree)
    parser.feed(html)
    parser.close()

    layers: dict[str, dict[str, ParsedField]] = {"json-ld": {}, "microdata": {}, "dom": {}, "marketing_copy": {}}
    product = _product_json(html)
    own_conflicts: list[FieldConflict] = []
    if product is not None:
        layers["json-ld"], own_conflicts = _fields_from_json_ld(product)
    layers["microdata"] = _fields_from_microdata(tree)
    layers["dom"], dom_extra = _fields_from_dom(tree)

    description = _description_text(tree)
    if description:
        copy = _marketing_copy_fields(description, dom_extra)
        layers["marketing_copy"] = copy

    fields, candidates, conflicts = _merge_layers(layers)
    conflicts = tuple(conflicts) + tuple(own_conflicts)
    name_field = fields.get("name")
    title = name_field.value if name_field is not None else dom_extra.get("title")
    everything = " ".join(node_text(node) for node in tree.walk())
    return ParsedPage(
        uri=uri,
        title=str(title) if title else None,
        fields=fields,
        candidates=candidates,
        conflicts=conflicts,
        injection=scan_injection(everything),
        chart_image_url=dom_extra.get("chart_image"),
        chart_alt=dom_extra.get("chart_alt"),
        figure_caption=dom_extra.get("figure_caption"),
        description=description,
        fit_note=str(fields["fit_note"].value) if "fit_note" in fields else None,
        sanitised_html=sanitise_html(html),
    )


# --------------------------------------------------------------------------- layers


_PROPERTY_ATTRIBUTES: dict[str, str] = {
    "colour": "colour",
    "color": "colour",
    "material": "material",
    "care": "care",
    "fit": "fit_note",
    "fit note": "fit_note",
}


def _fields_from_json_ld(product: Mapping[str, Any]) -> tuple[dict[str, ParsedField], list[FieldConflict]]:
    fields: dict[str, ParsedField] = {}
    conflicts: list[FieldConflict] = []

    def put(attribute: str, value: Any, raw: str = "", unit: str | None = None) -> None:
        if value in (None, "", []):
            return
        if attribute in fields and _same(fields[attribute].value, value) is False:
            conflicts.append(FieldConflict(attribute, (fields[attribute].value, value), "json-ld"))
        fields[attribute] = ParsedField(
            attribute=attribute,
            value=value,
            tier="json-ld",
            evidence_class=EvidenceClass.VERIFIED,
            confidence=0.95,
            unit=unit,
            raw=raw or str(value),
            gate_eligible=True,
        )

    if product.get("name"):
        put("name", str(product["name"]))
    brand = product.get("brand")
    if isinstance(brand, Mapping) and brand.get("name"):
        put("brand", str(brand["name"]))
    elif isinstance(brand, str):
        put("brand", brand)
    for key in ("sku", "gtin13", "gtin12", "gtin", "mpn"):
        if product.get(key):
            put("gtin" if key.startswith("gtin") else ("mpn" if key == "mpn" else "sku"), str(product[key]))
    if product.get("color"):
        put("colour", str(product["color"]))
    if product.get("material"):
        put("material", str(product["material"]))
    if product.get("category"):
        put("category", str(product["category"]))

    offers = product.get("offers")
    if isinstance(offers, list) and offers:
        offers = offers[0]
    if isinstance(offers, Mapping):
        if offers.get("price") is not None:
            put("price", _decimal(offers.get("price")), raw=str(offers.get("price")))
        if offers.get("priceCurrency"):
            put("currency", str(offers["priceCurrency"]).upper())
        if offers.get("availability"):
            put("availability", _availability(str(offers["availability"])))
        if offers.get("itemCondition"):
            put("condition", "new" if "New" in str(offers["itemCondition"]) else "unknown")
        shipping = offers.get("shippingDetails")
        if isinstance(shipping, Mapping):
            rate = shipping.get("shippingRate")
            if isinstance(rate, Mapping) and rate.get("value") is not None:
                put("shipping_cost", _decimal(rate.get("value")), raw=str(rate.get("value")), unit="money")
        returns = offers.get("hasMerchantReturnPolicy")
        if isinstance(returns, Mapping) and returns.get("merchantReturnDays") is not None:
            days = int(returns["merchantReturnDays"])
            put("returns_days", days, raw=str(days), unit="days")

    extra = product.get("additionalProperty")
    if isinstance(extra, list):
        for entry in extra:
            if not isinstance(entry, Mapping):
                continue
            name = str(entry.get("name", "")).strip().lower()
            value = str(entry.get("value", ""))
            if not value:
                continue
            attribute = _PROPERTY_ATTRIBUTES.get(name)
            if attribute is not None:
                put(attribute, value)
            elif "fit" in name:
                put("fit_note", value)
            elif "care" in name:
                put("care", value)
    return fields, conflicts


def _fields_from_microdata(tree: _Node) -> dict[str, ParsedField]:
    fields: dict[str, ParsedField] = {}
    for node in tree.walk():
        prop = node.attrs.get("itemprop")
        if not prop:
            continue
        attribute = _attribute_for(prop)
        if attribute is None:
            continue
        raw = node.attrs.get("content") or node.text.strip()
        if not raw:
            continue
        value = _coerce(attribute, raw)
        if value is None:
            continue
        fields[attribute] = ParsedField(
            attribute=attribute,
            value=value,
            tier="microdata",
            evidence_class=EvidenceClass.EXTRACTED,
            confidence=0.90,
            unit="days" if attribute == "returns_days" else None,
            raw=raw,
            gate_eligible=True,
        )
    return fields


def _fields_from_dom(tree: _Node) -> tuple[dict[str, ParsedField], dict[str, str]]:
    fields: dict[str, ParsedField] = {}
    extra: dict[str, str] = {}

    for node in tree.walk():
        if node.tag == "title" and node.text.strip():
            extra.setdefault("title", " ".join(node.text.split()))
        if node.tag == "figcaption" and node.text.strip():
            extra.setdefault("figure_caption", " ".join(node.text.split()))
        if node.tag == "img":
            source = node.attrs.get("src", "")
            alt = node.attrs.get("alt", "")
            if any(marker in f"{source} {alt}".lower() for marker in ("chart", "dimension", "size")):
                extra.setdefault("chart_image", source)
                extra.setdefault("chart_alt", alt)

    for label, value in _definition_pairs(tree):
        attribute = _label_attribute(label)
        if attribute is not None:
            _dom_put(fields, attribute, value)
    for node in tree.walk():
        classes = node.attrs.get("class", "").lower()
        text = " ".join(node.text.split())
        if not text:
            continue
        if "price" in classes:
            _dom_put(fields, "price_text", text)
        if "return" in classes:
            _dom_put(fields, "returns_text", text)
        if "description" in classes:
            extra.setdefault("description", node_text(node))

    price_field = fields.pop("price_text", None)
    if price_field is not None:
        price, code = parse_price(str(price_field.value))
        if price is not None:
            fields["price"] = _dom_field("price", price, str(price_field.value), unit=None)
        if code:
            fields["currency"] = _dom_field("currency", code, str(price_field.value))

    returns_field = fields.pop("returns_text", None)
    if returns_field is not None:
        match = _DAYS.search(str(returns_field.value))
        if match:
            days = int(match.group("days"))
            fields["returns_days"] = _dom_field("returns_days", days, str(returns_field.value), unit="days")

    if "chart_alt" in extra:
        measurements = _measurements_from_alt(extra["chart_alt"])
        if measurements:
            fields["measurements"] = ParsedField(
                attribute="measurements",
                value=measurements,
                tier="dom",
                evidence_class=EvidenceClass.EXTRACTED,
                confidence=0.70,
                unit="cm",
                raw=extra["chart_alt"],
                gate_eligible=False,
            )
    return fields, extra


def _marketing_copy_fields(description: str, dom: Mapping[str, str]) -> dict[str, ParsedField]:
    fields: dict[str, ParsedField] = {}
    text = " ".join(description.split())
    if re.search(r"\d{1,3}\s*%", text):
        fields["material"] = ParsedField(
            attribute="material",
            value=text,
            tier="marketing_copy",
            evidence_class=EvidenceClass.AI_INFERENCE,
            confidence=0.45,
            raw=text,
            gate_eligible=False,
        )
    if "fit" in text.lower():
        fields["fit_note"] = ParsedField(
            attribute="fit_note",
            value=text,
            tier="marketing_copy",
            evidence_class=EvidenceClass.AI_INFERENCE,
            confidence=0.45,
            raw=text,
            gate_eligible=False,
        )
    if "description" in dom:
        fields.setdefault(
            "description",
            ParsedField(
                attribute="description",
                value=dom["description"],
                tier="marketing_copy",
                evidence_class=EvidenceClass.AI_INFERENCE,
                confidence=0.55,
                raw=dom["description"],
                gate_eligible=False,
            ),
        )
    return fields


def _same(left: Any, right: Any) -> bool:
    """Two readings of one attribute agree, ignoring case and stray whitespace."""
    if left == right:
        return True
    return str(left).strip().lower() == str(right).strip().lower()


def _merge_layers(
    layers: Mapping[str, Mapping[str, ParsedField]],
) -> tuple[dict[str, ParsedField], dict[str, tuple[ParsedField, ...]], tuple[FieldConflict, ...]]:
    fields: dict[str, ParsedField] = {}
    candidates: dict[str, tuple[ParsedField, ...]] = {}
    conflicts: list[FieldConflict] = []
    attributes = sorted({attribute for layer in layers.values() for attribute in layer})
    for attribute in attributes:
        found = [layer[attribute] for layer in layers.values() if attribute in layer]
        if not found:
            continue
        found.sort(key=lambda item: TIER_RANK.get(item.tier, len(TIER_RANK)))
        candidates[attribute] = tuple(found)
        chosen = found[0]
        same_tier_values = {str(item.value) for item in found if item.tier == chosen.tier}
        if len(same_tier_values) > 1:
            peers = tuple(item.value for item in found if item.tier == chosen.tier)
            conflicts.append(FieldConflict(attribute, peers, chosen.tier))
        fields[attribute] = chosen
    return fields, candidates, tuple(conflicts)


# --------------------------------------------------------------------------- helpers


def _dom_field(attribute: str, value: Any, raw: str, unit: str | None = None) -> ParsedField:
    return ParsedField(
        attribute=attribute,
        value=value,
        tier="dom",
        evidence_class=EvidenceClass.EXTRACTED,
        confidence=0.80,
        unit=unit,
        raw=raw,
        gate_eligible=False,
    )


def _dom_put(fields: dict[str, ParsedField], attribute: str, text: str) -> None:
    value = _coerce(attribute, text)
    if value is None:
        return
    fields[attribute] = _dom_field(attribute, value, text)


def _attribute_for(prop: str) -> str | None:
    table = {
        "name": "name",
        "brand": "brand",
        "price": "price",
        "pricecurrency": "currency",
        "availability": "availability",
        "itemcondition": "condition",
        "color": "colour",
        "material": "material",
        "sku": "sku",
        "gtin13": "gtin",
        "gtin12": "gtin",
        "gtin": "gtin",
        "mpn": "mpn",
        "merchantreturndays": "returns_days",
    }
    return table.get(prop.strip().lower())


def _label_attribute(label: str) -> str | None:
    key = label.strip().lower().rstrip(":")
    table = {
        "material": "material",
        "composition": "material",
        "colour": "colour",
        "color": "colour",
        "returns": "returns_text",
        "delivery": "shipping_text",
        "care": "care",
        "fit": "fit_note",
    }
    return table.get(key)


def _coerce(attribute: str, raw: str) -> Any:
    text = " ".join(raw.split())
    if attribute in {"price", "shipping_cost"}:
        price, _ = parse_price(text)
        return price
    if attribute == "availability":
        return _availability(text)
    if attribute == "returns_days":
        match = _DAYS.search(text)
        return int(match.group("days")) if match else None
    if attribute == "currency":
        return text.upper() if len(text) == 3 and text.isalpha() else None
    if attribute == "condition":
        return "new" if "new" in text.lower() else "unknown"
    return text


def parse_price(text: str) -> tuple[Decimal | None, str | None]:
    """Read a price block the way a shopper does: the price being asked, and its currency.

    D-36: a block can hold several amounts ("was 240.00, now 198.00"); reading only the first
    reported a price the shop no longer charges. All amounts are scanned, a sale marker selects the
    one after it, and a currency stated anywhere in the block applies to the amount returned.
    """
    amounts: list[tuple[Decimal, str | None, int]] = []
    currency: str | None = None
    for match in _PRICE.finditer(text):
        amount = _decimal(match.group("amount"))
        if amount is None:
            continue
        code = match.group("code")
        if not code:
            code = {"$": "USD", "£": "GBP", "€": "EUR"}.get(match.group("symbol") or "")
        if code:
            currency = currency or code
        amounts.append((amount, code, match.start()))
    if not amounts:
        return None, None
    chosen = amounts[0]
    for marker in _SALE_MARKERS.finditer(text):
        after = [entry for entry in amounts if entry[2] > marker.start()]
        if after:
            chosen = after[0]
            break
    return chosen[0], chosen[1] or currency


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value).replace(",", "").replace(" ", ""))
    except InvalidOperation:
        return None


def _availability(text: str) -> str:
    lowered = text.lower()
    if "outofstock" in lowered or "out of stock" in lowered:
        return "out_of_stock"
    if "preorder" in lowered or "pre-order" in lowered:
        return "preorder"
    if "instock" in lowered or "in stock" in lowered:
        return "in_stock"
    return "unknown"


def _description_text(tree: _Node) -> str | None:
    for node in tree.walk():
        classes = node.attrs.get("class", "").lower()
        if classes.startswith("description") or node.attrs.get("id", "").lower() == "description":
            text = node_text(node)
            if text:
                return text
    for node in tree.walk():
        if node.tag == "p":
            text = node_text(node)
            if len(text) > 120:
                return text
    return None


def _measurements_from_alt(alt: str) -> dict[str, Decimal]:
    found: dict[str, Decimal] = {}
    for index, match in enumerate(_MEASUREMENT_PAIR.finditer(alt)):
        value = _decimal(match.group("value"))
        if value is None:
            continue
        unit = match.group("unit").lower()
        factor = Decimal("1")
        if unit == "mm":
            factor = Decimal("0.1")
        elif unit.startswith("in"):
            factor = Decimal("2.54")
        elif unit == "m":
            factor = Decimal("100")
        centimetres = value * factor
        axis = (match.group("axis") or "").lower()
        key = _AXIS_KEYS.get(axis) or ("width_cm" if index == 0 else "height_cm" if index == 1 else "depth_cm")
        found[key] = centimetres.quantize(Decimal("0.01"))
    return found


def _definition_pairs(tree: _Node) -> Iterable[tuple[str, str]]:
    nodes = tree.walk()
    for position, node in enumerate(nodes):
        if node.tag != "dt":
            continue
        for following in nodes[position + 1 :]:
            if following.tag == "dd":
                yield " ".join(node.text.split()), " ".join(following.text.split())
                break
            if following.tag == "dt":
                break


def node_text(node: _Node) -> str:
    parts = [node.text]
    for child in node.children:
        parts.append(node_text(child))
    return " ".join(" ".join(parts).split())


class _Node:
    __slots__ = ("tag", "attrs", "parent", "text", "children")

    def __init__(self, tag: str, attrs: dict[str, str], parent: _Node | None, text: str) -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.text = text
        self.children: list[_Node] = []

    def walk(self) -> list[_Node]:
        nodes = [self]
        for child in self.children:
            nodes.extend(child.walk())
        return nodes


class _TreeBuilder(HTMLParser):
    def __init__(self, root: _Node) -> None:
        super().__init__(convert_charrefs=True)
        self.root = root
        self.stack: list[_Node] = [root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {key: value or "" for key, value in attrs}
        node = _Node(tag.lower(), attributes, self.stack[-1], "")
        self.stack[-1].children.append(node)
        if tag.lower() not in VOID_ELEMENTS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        for position in range(len(self.stack) - 1, 0, -1):
            if self.stack[position].tag == lowered:
                del self.stack[position:]
                return

    def handle_data(self, data: str) -> None:
        self.stack[-1].text += data


def _json_blocks(html: str) -> list[Any]:
    payloads: list[Any] = []
    for block in _LD_SCRIPT.findall(html):
        try:
            payloads.append(json.loads(block))
        except json.JSONDecodeError:
            continue
    return payloads


def _product_json(html: str) -> Mapping[str, Any] | None:
    for payload in _json_blocks(html):
        found = _find_product(payload)
        if found is not None:
            return found
    return None


def _find_product(payload: Any) -> Mapping[str, Any] | None:
    if isinstance(payload, list):
        for item in payload:
            found = _find_product(item)
            if found is not None:
                return found
        return None
    if not isinstance(payload, Mapping):
        return None
    kind = payload.get("@type")
    kinds = kind if isinstance(kind, list) else [kind]
    if any(str(entry).lower() == "product" for entry in kinds):
        return payload
    for key in ("@graph", "mainEntity", "itemListElement"):
        if key in payload:
            found = _find_product(payload[key])
            if found is not None:
                return found
    return None


__all__ = [
    "EXTRACTOR_VERSION",
    "FieldConflict",
    "InjectionFlag",
    "ParsedField",
    "ParsedPage",
    "parse_price",
    "parse_product_page",
    "sanitise_html",
    "scan_injection",
]
