# Timberline Supply · ecommerce search dataset proposal

Timberline Supply is a fictional US home-improvement retailer. A shopper should be able to find a replacement part from a partial model number, distinguish a drill kit from the bare tool, compare paint by coverage and pack size, and see which nearby branch can actually fulfill an order. An operator should be able to reserve the last unit while that search is open and watch the pickup result change.

This folder defines the proposed corpus, population method and first demo. The numbers below are design targets. The first implementation milestone is a small end-to-end slice with the same record grains as the full retailer.

## Evidence for the scale

| Retail observation | Consequence for the fixture |
|---|---|
| Lowe’s operated 1,748 stores at FY2024 year-end. [Earnings release](https://corporate.lowes.com/newsroom/press-releases/lowes-reports-fourth-quarter-2024-sales-and-earnings-results-02-26-25) | A 500-store regional or multiregional chain is a meaningful fraction of a national footprint. |
| Home Depot says a typical store stocks roughly 30,000–40,000 items **during the year**, with a broader assortment online. [FY2024 10-K, Products and Services](https://ir.homedepot.com/~/media/Files/H/HomeDepot-IR/reports-and-presentations/quarterly-earnings/2024/q4-2024-10-k.pdf) | Target 30,000 ranged SKUs per store in our snapshot. This is an assumption about concurrent assortment. A ranged SKU can have zero stock. |
| Tractor Supply reported more than 325,000 online products and describes pickup and ship-to-store. [FY2024 annual report, pp. 7–10 of the 10-K](https://corporate.tractorsupply.com/files/doc_financials/2024/ar/2024-Tractor-Supply-Company-Annual-Report-vFinal.pdf) | Model 400,000 sellable SKUs, including an extended aisle. Retailers use different definitions of “product.” |
| Dunelm operates 204 stores with home delivery and Click & Collect. Its commerce search case study tracks zero-result searches. [Google Cloud customer study](https://cloud.google.com/customers/dunelm) | Evaluate project-language queries, genuine no-match cases, and availability by fulfillment method. |
| The McAuley Lab’s Tools and Home Improvement category has about 27M reviews across 1.5M reviewed items. Its records distinguish reviewed variants and parent items. [Amazon Reviews ’23](https://amazon-reviews-2023.github.io/index.html) | Keep review text, variant identity and family rollups. Many low-traffic items should have no reviews. This is marketplace evidence for shape, not an estimate of a retailer’s review count. |

## Proposed population

| Entity | Laptop demo | Full retailer |
|---|---:|---:|
| Stores / distribution centers | 8 / 2 | 500 / 12 |
| Price zones | 3 | 20 |
| Product families / sellable SKUs | 1,000 / 4,000 | 100,000 / 400,000 |
| Average store assortment | 600 SKUs | 30,000 SKUs |
| Current store × SKU rows | 4,800 | 15,000,000 |
| Consumer reviews (including rating-only) | 10,000 | 4,000,000 |
| Scripted search intents / independently judged free-text queries | 40 / 100 | 250 / 1,000 |

A dense full-scale matrix would have 200M store × SKU pairs. The proposed 15M rows encode only ranged pairs. Preserve the distinction between absent, ranged but sold out, reserved, and available. DC stock is a separate population. A nationally shippable SKU can be absent from every store assortment.

Use 12–16 departments with roughly 300 leaves at full scale. Start with drills and batteries, plumbing fittings, interior paint, and flooring. These exercise platform compatibility, nominal versus actual sizes, tint/base/sheen combinations, coverage, and case-versus-piece pricing. Extend into hardware, lighting, electrical, lumber, garden, storage, appliances and seasonal merchandise. Give each leaf its own required attributes, optional facets, units, allowed combinations and variant-size distribution. Four SKUs per family is an overall mean. A single replacement motor, a six-size fastener line and a paint family with dozens of combinations should coexist.

## Source-of-truth records

| Relation and grain | Fields that affect search or the demo |
|---|---|
| Category; attribute definition per leaf | Stable hierarchy IDs, browse paths, aliases, typed fields, unit conversions, facet/display rules. Model case pack and sell unit explicitly. |
| Brand, manufacturer and supplier | Distinct IDs, private-label flag, brand aliases, supplier lead time. One supplier can serve multiple brands. |
| Product family | Product ID, primary and secondary categories, brand, series, title, description, bullets, lifecycle, media references, shared specs. Several families can share a battery platform. |
| SKU / variant | SKU ID, family ID, manufacturer part number, optional synthetic barcode, variant axes, structured specs, dimensions, pack quantity, order unit, effective dates. Keep display strings such as “1/2 in.” alongside canonical numeric values. |
| Compatibility and accessories | Directed typed edges between SKU, family or platform IDs. Record connector, thread standard, voltage or adapter conditions so equal nominal size alone cannot prove a fit. |
| Store, DC and service area | Node ID and kind, region, price zone, coordinates, timezone, pickup hours/cutoff. Postal areas map to eligible fulfillment nodes and lead times. |
| Assortment / inventory | SKU × node assortment and validity; on-hand, reserved, safety stock, inbound quantity and ETA, per-key sequence and timestamp. Pickup quantity = max(0, on-hand − reserved − safety stock), subject to pickup eligibility. |
| Seller offer and price history | SKU, seller, fulfillment channel, currency, sell unit, base cents, scope (national/zone/store), start/end. Resolve valid store override before zone before national. Include seller-shipped extended aisle. |
| Promotions | Eligible offer IDs or categories, discount, start/end, minimum quantity, audience, stackability. Compare prices for a specified basket, shopper class and instant. V1 demo uses one public non-stacking sale at a time. |
| Review and moderation | Review ID, SKU purchased, parent family, stars, optional title/body, verified flag, posted time, helpful votes and moderation state. Only published reviews count. Derive rating histograms and family aggregates. |
| Query, judgment and interaction | Query text, locale, intent, store/time context, query-family split, graded query–SKU judgments. Synthetic session impressions/clicks/cart events can exercise popularity and personalization separately from human judgments. |
| Change event | Event ID, entity key, source sequence, effective and arrival times, absolute after-state. Include repeated delivery, out-of-order delivery and late correction. Replaying the same stream must converge. |

Use USD, US English, a fixed business clock and fictitious brands for the first release. Keep normalized snapshots and ordered changes in partitioned Parquet. Export only small inspectable examples to Git. Search documents and the public-API load files are rebuildable projections. Measure bytes/row, compression and fan-out on the pilot for each relation before allocating storage for the full build.

## One purchase decision, worked through

At 10:00 local time a customer searches for **“20 volt drill with battery under $130 pickup today.”** Family F17 has bare-tool SKU D17-B at $89 and kit SKU D17-K with one 2 Ah battery and charger. Its national kit price is $139. A $119 zone sale applies at stores A and B until noon. A compatible $39 battery is a complement. A similar 12 V kit is a near miss. Record inclusions on the sellable SKU so a family-level text match cannot incorrectly qualify the bare tool.

| Kit inventory at 10:00 | On hand | Reserved | Safety | Pickup quantity |
|---|---:|---:|---:|---:|
| A | 3 | 1 | 1 | 1 |
| B | 7 | 2 | 1 | 4 |

A reservation at A changes reserved from 1 to 2. The kit drops out of A’s pickup-only result and remains eligible at B. A receipt of 12 units restores it at A. At noon the kit exceeds the budget at both stores unless another valid offer applies. A family card should show the price and stock of the **same qualifying variant and offer**. A review of the bare tool can contribute to the family histogram but cannot establish that the kit includes two batteries.

## How to populate it

1. **Build the factual spine in code.** Assign stable keys from dataset version, seed and entity coordinates. Generate category-specific product recipes, then enumerate valid variant combinations. Build assortment from a common core, regional overlap, branch-format and climate preferences, plus an online-only tail. Correlate velocity, reviews, stock depth, stockouts and replenishment. Give seasonal and clearance items distinct histories. Publish observed distributions from each snapshot, including empty-review families and per-store assortment percentiles.
2. **Use public data where it preserves meaning.** The ESCI release supplies product text and graded query–product pairs. Preserve its product ID + locale join, label, split and original candidates in a separate relevance track. An ESCI label applies to that original product. For Amazon Reviews ’23, profile category depth, variant counts where observable, lengths, verified share and review-count skew. Reviewed-item sampling omits zero-review products. Inspect source terms and record release, checksum, transformations and permitted redistribution before including payloads. Neither source supplies branch assortment, live reservations or zone prices. [ESCI files and fields](https://github.com/amazon-science/esci-data) · [Reviews and metadata fields](https://amazon-reviews-2023.github.io/index.html)
3. **Give Gemma bounded writing assignments.** The harness supplies immutable SKU facts, audience, one use case and a writing brief. Generate family copy once, variant-specific bullets only for actual differences, and review text from an assigned star rating, verified purchase, SKU and plausible experience. Generate shopper queries from intent briefs, including misspellings, trade terms, units and project language. Keep product copy and held-out queries in separate generations. Templates are appropriate for model numbers, unit labels and stock messages. Rating-only rows need no prose.
4. **Start with a text pilot.** Use the local GPU-hosted Gemma 4 12B IT QAT service. Sample 25 families in each of the four starting domains, write family descriptions, 200 reviews and 100 queries across those families. Include wrong-size returns, rating-only records and ambiguous queries. Cache accepted responses keyed by fact hash, brief, model revision, decoding parameters and prompt version. Preserve original responses and retry rejected records individually. Seeded structured data is reproducible; freeze the accepted text artifact by checksum for byte-reproducible releases.
5. **Choose the least expensive writer that passes.** Reject invented numbers, inclusions, approvals, warranties, incompatible pairs, duplicated copy and malformed output with deterministic validators where possible. Blind-review a stratified sample for factual support, trade vocabulary, diversity and naturalness; keep hidden SKU facts available to reviewers. Proposed acceptance: zero material contradictions in 100 inspected outputs and at least 90 judged publishable with no edit. Break out pass rates by task. On failure, tighten the brief and compare the cached local 26B-A4B model on the same hard cases. Use a small OpenRouter comparison only for tasks still below threshold. Compare dollars and wall time per **accepted** 1,000 records including retries; use current quotes, measured token lengths and acceptance rates. Scale only after inspecting this sample.
6. **Build one demo through the public API.** A local reference calculation resolves eligibility, current price, pickup and rating at a fixed time. Index searchable facts via SloopDB’s canonical HTTP write route. Compare a national SKU projection with a local SKU × store projection for pickup-heavy queries. Record write amplification for catalog edits and stock changes. The storefront selects a branch and matching variant, shows price and pickup promise, and provides reserve, receive and advance-clock controls. The test harness compares public query responses to the independent calculation.

## Text volume and pilot economics

A concrete sizing scenario gives 20% of four million reviews written bodies averaging 55 output tokens. That alone yields **44M output tokens**. Another 100,000 family descriptions and bullet sets averaging 120 output tokens add **12M**. These are provisional assumptions to replace with measured pilot lengths and the chosen written-review share. At a measured 100 accepted output tokens/second, 56M tokens would occupy about 6.5 days of continuous generation, excluding prompts, variants and queries. For a hosted comparison multiply measured input and output token counts separately by the provider's rates. The laptop demo can use a frozen text pack, so rebuilding or replaying a benchmark needs no inference service.

## First workloads and acceptance

| Workload | What the harness should establish |
|---|---|
| Known item / part lookup | Exact model match, punctuation variants and brand aliases; report top-1 accuracy. |
| Project or substitute search | Separate exact, substitute, complement and irrelevant results; nDCG@10 on held-out, independently judged queries, reported by intent. Include legitimate zero-result searches. |
| Scoped browse and facets | Category + size + compatible platform + price + pickup in one branch. Compare exact eligible SKU IDs, distinct family counts and facet counts with the reference. |
| Live inventory and promotions | Reserve last sellable unit, deliver the event twice, ingest an older event, restock, expire the sale. Verify the affected store and an unaffected neighbor after every step. |
| Mixed reads and updates | Measure public API query p50/p95/p99, durable write ACK to first correct result, failures/timeouts and indexing throughput while replaying both ordinary churn and a hot-store burst. Record dataset version, engine SHA, hardware, cache state, concurrency, read/write mix and correctness gates. |

The first release decision is whether the pilot represents this shopping experience well enough to scale. A full national corpus, public-source redistribution and paid model calls can follow that decision independently.
