# Data sources — the ten questions from the brief

This answers, in order, the ten questions in the brief. Each answer separates what the repository
already does from what the paid Phase A proof must decide, because the second is a commercial and
legal question per vendor, not a design question. No vendor below is treated as approved: we have
not read its current terms, so naming it is a candidate, not a commitment.

## What exists today

Nothing in this build talks to a live retailer. Every source is a fixture, and one `live_stub`
connector exists solely to refuse: it will not answer until it has a rights-register entry (register
id and terms URI) and credentials. That is deliberate — it makes "we have access" a fact recorded in
code rather than an assumption in a slide.

What the code does provide is the machinery a real source must satisfy:

- **A connector contract** (`backend/shopping_agent/connectors/base.py`). A source declares a
  capability manifest — the fields it can supply, which of them exist only on a detail page, its
  paging shape, rate limit, freshness TTLs (critical and detail, in minutes), published cost, and a
  rights profile. A manifest that promises a field the connector cannot reach is rejected before it
  answers.
- **Certification** (`connectors/certify.py`), seven checks per source: manifest consistency, schema,
  pagination against the source's own declared total (so silent truncation is a failure), retry
  idempotency on the same cursor, rate-limit enforcement (a burst must be refused with a wait and then
  answered), freshness against its TTL, and duplicates surfaced intact rather than collapsed.
- **A feasibility-report kit** (`shopping_agent/poc/`), the go/no-go instrument: given a source it
  writes the offers, requests, retries, duplicates, identity rate, freshness, per-field coverage and
  missing rate, cost per 1 000 offers from the published price, and PASS/FAIL for A1 access, A2
  quality and A3 freshness against thresholds you can change (`backend/shopping_agent/poc/gates.yaml`).
- **The downstream half**: normalisation, dedupe, the retrieval funnel, the market read, enrichment,
  the claim/evidence layer and the ranking gates, so a certified source drops into a machine that
  already knows what to do with it.

## 1. Which sources do you recommend for the first MVP, and why

A mixed set of three to five, chosen so that each shape of access is proven once, and so that one
vendor's terms change cannot take the product down. In descending order of confidence:

1. **Affiliate-network product feeds** (Awin, Rakuten Advertising, Impact, CJ). These are the
   broadest lawful source of price, image, availability and basic attributes, with usage rights stated
   in the network agreement, and they are built for exactly this: listing thousands of offers and
   sending the buyer to the retailer. Their weaknesses are staleness and thin attributes, which is why
   they are not the only source.
2. **A marketplace or retailer API** (eBay's Browse API is the obvious first; a retailer partner API
   where one exists). This is where variant-level identity, live stock and structured condition data
   come from, with a contract and a quota instead of a page.
3. **One licensed product-data provider** as an identity and coverage backstop — GTIN/MPN resolution,
   structured specifications, category taxonomy. It does not sell the offer; it keeps identity honest
   when two shops describe the same coat differently.
4. **One permitted-extraction target**, only where robots, terms and a rights-register entry allow it,
   to exercise the dynamic-page path on a real site rather than a capture. This is the last source we
   add and the first we switch off.
5. Optionally, **one retailer direct feed** for a category you care most about, where a commercial
   relationship exists.

Why this mix rather than one big provider: no single vendor covers breadth, freshness, identity and
rights at once. A licensed catalogue is complete and stale; a feed is broad and thin; an API is fresh
and narrow. The architecture assumes this — sources are interchangeable behind one contract, and the
market read has to state its coverage because every answer is a sample.

Phase A decides the specific vendors on your three categories, and the feasibility report is the
evidence: per-field coverage on coats, sneakers and handbags, identity rate, freshness, and measured
cost per 1 000 offers against A1–A3. A source that fails A2 on composition is not rescued by a
cheaper price per call.

## 2. Broad discovery without deep-scraping every product page

Three cheap stages before anything expensive happens.

1. **Bulk listing search.** Feeds and APIs return many offers per request. The funnel plans one query
   per requirement axis and pages through list endpoints only — caps live in
   `data/config/funnel.yaml` (three pages, twenty records per query, sixty per source by default,
   tuned per source). Every retrieved offer becomes a stored observation; nothing is fetched twice in
   a mission.
2. **Deterministic prefilter.** Budget, exclusions, availability for the destination, deadline, size
   availability and category requirements cut the set, each with a recorded reason, before a single
   product page is opened. The reason matters: a buyer who sees "eleven removed, six over budget" can
   tell a thin market from a broken query.
3. **Enrichment only on the shortlist.** Page parsing, size charts and reviews run on at most twenty
   survivors, with per-brand and per-source caps so one shop cannot fill the list. The shortlist is
   deliberately diverse and carries the options whose facts are least certain, because that is where a
   page read changes the answer.

Deep reads are therefore a bounded function of the shortlist, not of the market. On the fixtures the
whole journey reads ten to twenty offers and opens a handful of pages.

## 3. Dynamic, JavaScript-heavy pages where permitted

Only for domains with a rights-register entry, and always behind the same connector contract, so the
engine cannot tell a rendered page from a feed.

- Structured data first: JSON-LD, embedded application state, then the XHR/JSON endpoint the page
  itself calls. The parser already prefers JSON-LD and microdata and falls back to the DOM last.
- A render adapter (headless browser) is the third path, not the first. It is Phase A work: the
  contract, the page-source kind, the robots gate (a page connector is refused at manifest validation
  unless its rights profile says robots allow the read) and the disable switch exist; the adapter is
  what Phase A builds once a domain is permitted.
- Every capture is kept as a regression fixture, so a layout change is a failing test rather than a
  silent misread, and field-distribution canaries flag a mapping that starts returning blanks.
- One switch per source: disabled means it refuses with a typed error, and the market read says the
  coverage fell rather than pretending the shop vanished.

## 4. OCR and vision for image size charts and specifications

The order is fixed: image → text → validation → claim, and a claim never becomes stronger than the
evidence supports.

1. **OCR** reads the chart or label. The extractor records the image URL, the region and its version.
2. **Validation** rejects what cannot be true: units must be recognised, sizes must increase
   monotonically, measurements must sit in a plausible range for the category, and a row must keep its
   size label when roles are re-derived. A chart that fails validation produces no number at all.
3. **Classification.** Above the confidence floor the fact is *extracted*; below it, *AI inference*.
   Vision is used for style and obvious visual attributes, never to invent a material percentage or a
   measurement.
4. **The gates only accept extracted facts.** A hard gate (fit, size, composition) cannot pass on an
   inferred value; the product says it does not know and asks, rather than guessing. Conflicting
   charts or mixed units produce "no recommendation", which is a valid answer.

## 5. Normalising variants, sizes and offers across retailers

The graph is Product → Variant → Offer, and identity is what makes it a graph.

- **At ingest**: currency and units are normalised (money as decimal plus ISO code, never float);
  sizes are parsed into a canonical scale with the source's own label kept beside it; colours and
  materials are mapped through a shared vocabulary; categories come from playbooks
  (`data/playbooks/coat.yaml`, `sneaker.yaml`, `handbag.yaml`) so "fit" means the same thing in every
  shop.
- **Identity ladder**: GTIN/MPN where both sides state it; then canonical URL; then a bounded match on
  brand, model, colour and size with an identity confidence score. Low confidence cannot enter a hard
  gate — an uncertain match is not a cheaper alternative, it is a different product.
- **Dedupe**: the same offer reached through two sources collapses to one, so market counts are offers
  and variants, not rows. Duplicates are surfaced by certification rather than silently dropped, which
  is how we know the dedupe is working.
- **What the buyer sees**: variant-level facts on the card (the size and colour the offer actually is),
  and a link labelled exact only when the shop URL names that variant.

## 6. Preventing stale price, availability and delivery information

Freshness is per field and per source, not a single "last updated" stamp.

- Each source declares a **critical TTL** (price, stock) and a **detail TTL** in its manifest; a price
  older than the critical TTL is not a price, it is *Refresh needed*, and it is excluded from the
  choice.
- Every observation carries `observed_at`; every claim carries the observation it came from, so the
  age shown is the age of the fact, not of the page render.
- The market read reports missing rates and refuses to describe a market below its coverage floors
  (five variants, two sources, no more than 60 % missing on the least-reported attribute).
- At hand-off a **final revalidation** re-reads the record against the critical TTL and can swap the
  choice. If it cannot refresh, it says so and asks the buyer to confirm on the shop's page. It never
  calls an old price current.
- Delivery estimates are treated as claims with their own source and date, and a shop that states no
  delivery cost leaves the total labelled incomplete rather than zero.

## 7. Distinguishing verified product facts from AI inference

Nine evidence classes are stored on every claim: verified, extracted, review-derived, calculated,
estimated, ai-inference, unknown, conflicting, stale. Confidence is a separate field, because "read
from the page" and "80 % sure" are different statements.

- A **resolution table** decides, per attribute, which class wins when a shop, a chart and a review
  disagree; the table is versioned with the ranking configuration, so an answer can be replayed.
- A **checker** refuses any user-facing sentence whose facts are not backed by a current claim. That
  is the mechanism behind "the language model cannot fill a gap with a guess": it is not asked to.
- The interface labels each fact (verified / extracted / inferred / unknown) and shows the rule it was
  judged against, so the buyer can see why an option was excluded.

## 8. Controlling language-model and vision cost across thousands of products

Deterministic first, always.

- Retrieval, normalisation, filtering, market statistics and ranking are pure code. They cost CPU, not
  tokens, and they run on the whole retrieved set.
- The shipped journey makes **no model call at all**: intake and clarification are rule-based, and the
  answer is composed from claims. Model spend today is zero, which is the cheapest possible control.
- Where a provider is added (Phase B), the seam is one interface with a per-mission, per-stage budget,
  a cache keyed by content hash, and a circuit breaker that degrades to the rule-based path and
  labels the output as rule-based.
- Vision is bounded twice: only on the shortlist, and only where a structured field is missing. OCR is
  local; a vision call that is not needed is not made.
- The funnel caps themselves are the first cost control: pages, records per query, records per source
  and shortlist size all live in configuration, so cost is a tuning decision with a number attached.

## 9. What has to change for authorised checkout, tracking and returns

The hand-off is the seam, and it is deliberately narrow: a mission ends with one revalidated offer and
an exact variant link. To go further:

- **Order intent**: the offer gains a cart reference; a new service takes the buyer's authorisation
  and places the order through the retailer's own checkout or affiliate deep link. Payment credentials
  never enter this system in the first version.
- **A consent and identity service**: who the buyer is, what may be stored, how it is exported and
  deleted. The profile store and its export/delete paths exist; entitlement and payment are the new
  parts.
- **Webhook ingestion** for order and shipment events from each retailer, mapped to the same offer and
  variant identity so tracking does not become a second product.
- **Returns**: return windows and conditions are already attributes on the offer; the new work is
  initiating a return and recording its outcome.
- **Outcome learning**: the mission record learns which choice the buyer actually took, which is what
  turns a recommender into an agent. That needs the order link above.

None of these change the connector contract; all of them change what a mission is allowed to do after
the hand-off.

## 10. Primary technical risks

1. **Data rights and terms.** Mitigation: a rights-register entry per source, a manifest that cannot
   claim a field it cannot reach, a robots gate on page sources, and a per-source disable switch. This
   is the risk that can stop the project, which is why Phase A is paid and gated.
2. **Attribute coverage** — composition, size charts, delivery. Mitigation: the feasibility report
   measures per-field coverage and missing rate before commitment; the gates treat a missing mandatory
   fact as unverified, not as a pass.
3. **Stale offers.** Mitigation: per-field TTLs, age on every claim, exclusion from the choice, and a
   final revalidation at hand-off.
4. **Variant identity and links.** Mitigation: the identity ladder with a confidence score, no
   low-confidence match into a gate, and a link called exact only when the URL names the variant.
5. **Vision and OCR errors.** Mitigation: validation before classification, a confidence floor,
   extracted-only for hard gates, and contradictions producing "no recommendation".
6. **Cost per mission.** Mitigation: no model call in the shipped path, deterministic funnel with
   configured caps, and (when a provider is added) per-stage budgets with a circuit breaker.
7. **Privacy of body measurements.** Mitigation: consented profile facts only, export and delete,
   derived copies purged, and no measurement requirement for a recommendation.

The measurable signals for each sit in the feasibility report, the market coverage block, the
evidence labels and the per-source health endpoint — not in a risk register that nobody reads.

## Appendix — the numbers in this build

| Setting | Value | Where |
|---|---|---|
| Critical / detail TTL (feed) | 60 / 240 min | `connectors/fixture_feed.py` |
| Critical / detail TTL (API) | 30 / 120 min | `connectors/fixture_api.py` |
| Critical / detail TTL (page) | 240 / 1440 min | `connectors/fixture_page.py` |
| Funnel caps | 3 pages, 20/query, 60/source, shortlist 20, 3 per brand, 8 per source | `data/config/funnel.yaml` |
| Coverage floors | 5 variants, 2 sources, ≤60 % missing | `data/config/coverage.yaml` |
| Hard gates | 7, in the order of the ranking specification | `ranking/constraints.py` |
| Coverage floor for the suite | 80 % lines | `pyproject.toml` |
