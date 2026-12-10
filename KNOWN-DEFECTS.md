# Known limitations — Shopping Agent

This is the client-facing list of every known limitation in the delivered build, written at hand-over
(2026-12-10). Nothing here blocks the product; each item is either a deliberate scope line agreed at
design or a cosmetic blemish we chose not to hide.

**Severity: all items below are P2 (cosmetic or scoped). There are no open P0 or P1 defects.**

## Read this first

**The shops in this build are a fixture catalogue, not the live web.** Every listing comes from a
captured sample of a real shop's page shape. The hand-off link opens a placeholder address
(`https://fixtures.example/pages/...`) that does not resolve, because connecting a live retailer is the
Phase A decision that needs your credentials and rights-register entries — see
`DELIVERY.md` → *Deliberately excluded from this build*, item 1, and `docs/DATA-SOURCES.md`.
Product names, prices, sizes and reviews are realistic sample data, so the flow is honest about what a
live catalogue would produce; the domain behind the link is not.

## Display and copy

1. **Hand-off link is a fixture address.** As above: the revalidation, the exact-variant link logic and
   the age-of-price warning are all real; the shop domain is a placeholder that will not load. The
   hand-off panel repeats the "sample catalogue" caveat in its copy.
2. **Zero-result market screen mixes counts.** With a request that no option survives (e.g. a marathon
   shoe outside the fixture catalogue), the market tiles print "10 offers from 0 shops" and "size
   missing on 100% of 0 variants" beside "3 of 3 shops answered". The numbers are each computed
   correctly from different populations; read together they contradict. The result list itself and the
   "honest way back" advice are correct.
3. **Singular/plural in one sentence.** "only 1 other option(s) were compared" in the *What you give
   up* copy.
4. **Two reasons share one wording.** The *Why it won* list can show "Delivered cost is the strongest
   part of why it came first" and "Evidence confidence is the strongest part of why it came first" as
   separate lines with the same sentence shape.
5. **"Honest way back" suggestions are text, not buttons.** The relaxation advice on a thin result is
   readable but not clickable; you re-state the request to act on it.
6. **Validation errors use the framework's wording.** A malformed API request answers FastAPI's
   `{"detail": …}` shape rather than the product's own error envelope. The app itself never shows this
   to a user; it matters only if you call `/api/v1` directly.

## Deliberate scope

The six exclusions in `DELIVERY.md` (live retailer connections, a language-model provider, a
JavaScript-render adapter, checkout and returns, production hosting, a fourth category playbook) are
agreements, not gaps. The demo's first load fetches Pyodide from a public CDN; after that first load the
shell is cached by the service worker and the app reopens offline.

## How to report a bug

Reply to the hand-over email with what you did, what you expected and what happened. Anything that
blocks the documented flow from request to exact retailer link is treated first.
