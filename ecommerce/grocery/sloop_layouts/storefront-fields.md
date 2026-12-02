# Extending the three layouts to the whole storefront

The [layout runners](README.md) exercise product identity, ranked text, category counts, local stock and prices. The following projection design covers the remaining storefront fields and identifies experiments to run as those feeds become available. The [retail source model](../model/README.md) owns the definitions, effective dates and business rules. All three layouts should consume the same source snapshot, change stream, business clock and shopper context.

## Catalog and local commerce

| Data a shopper needs | Normalized | SKU catalog + local state | Store listing |
|---|---|---|---|
| Brand, family title and editorial copy, category IDs and ancestors, family asset references | One family document. Retrieve all variants that match the shopper's constraints. | Copy into each SKU. | Copy into each ranged listing. |
| GTIN, retailer SKU, variant title, pack count, net amount and unit, weighted sale unit | One SKU document with its family ID. | Native SKU fields. | Copy from the exact SKU into each listing. |
| Label revision, ingredients, affirmative dietary claims, declared allergens, warnings, nutrition facts and basis | Filterable facts live on the SKU. Retrieve detailed nutrition and provenance by revision when opening a product. | Same SKU grain. | Copy the fields used for eligibility and facets into the listing. Keep the revision ID for details. |
| Store and mode assortment, sellable quantity, eligibility for pickup or delivery | Local state keyed by store, SKU and mode where the mode changes the value. | Same local state. | Listing key includes mode where necessary. A zero-stock listing remains distinguishable from an unranged SKU. |
| Price, sale conditions and comparable unit price | Chain price and selling unit on SKU. Resolve current zone/store/mode overrides from local state. | Same resolution. | Project regular and public selling price, currency, price basis and applicable offer ID into the listing. Update affected listings at price-book boundaries. |
| Review stars, count and individual reviews | Aggregate by the review subject. Read paginated review text separately on detail. | Copy family aggregates to variants only when reviews were collected at family grain. | Repeat the displayed rollup per listing or fetch it for the result page. Preserve the subject ID in either case. |

Store monetary amounts as integer minor units and quantities with their unit and scale. A price per kilogram and a price per pack need a common denominator for a unit-price sort. Preserve unknown and advisory allergen states. Require affirmative supporting evidence for an exclusion filter. Keep image/source URLs, credit and the preferred asset's revision together. An alternative image for a similar pack is illustrative.

A search result and its facets must use the same store, mode, text membership, business time and dietary evidence. In a grain with multiple variants or modes, deduplicate at the chosen display grain before counting a family or SKU facet. A disjunctive brand facet retains the other selected filters while varying brand. The measured runners check department counts at SKU grain. Full disjunctive faceting is a separate workload.

## Promotions and promoted products

Use a separate **offer** projection keyed by offer ID and a **placement candidate** keyed by flight, surface and featured SKU. Both work with each organic layout. Keep offer qualification pools and reward pools distinct. A placement candidate carries its initiative and creative IDs, approval state, start and end instants, surface/slot, eligible markets and fulfillment modes, positive and negative keyword rules, category IDs with descendant semantics, priority or bid, and any deal required to support its creative.

- **Search and browse.** Retrieve potential placements for the surface, store, business time and query or category. Apply exclusions, approval and feature windows. Verify the exact featured SKU against the same stock, dietary, price and mode filters used for organic results. Restrict a pickup-only offer to pickup requests and evaluate its local business-time window as a half-open interval.
- **Rendering.** Resolve offers using the shopper and basket context. An anonymous shopper may see a sponsored item at regular price. A clipped coupon may discount an ordinary organic result. Deduplicate by displayed SKU, label the winning placement, and preserve organic result totals and facet counts.
- **Changing state.** A flight ending invalidates its placements. A zone sale ending changes effective prices of the affected listings. A coupon clip updates the shopper’s eligibility record. Keep budgets, redemption limits, exposure counters and receipt reconciliation with their authoritative services. Record a billable impression only after a qualifying placement renders.

The weekly feed already supplies [offers, placements and triggers](../generation/README.md). The storefront exercises a guest subset of these rules. The three engine runners currently compare organic search and price/stock propagation. Sponsored retrieval, auctions, member targeting and coupon redemption require separate workloads.

## Recommendations and fulfillment

Project recommendation edges by source SKU or family, destination, relationship, evidence or score, and model/release date. Keep complements, alternatives and explicit approved substitutions distinguishable. A product-page shelf can hydrate the top candidate edges against current local state. A checkout substitute must also meet line-specific dietary, price, size and approval constraints. Recompute ranked edges on their own schedule. A store stockout should suppress an unavailable recommendation as soon as local state is visible. The existing shop generates related products with catalog rules.

Keep order lines, payment, stock holds, final weighed quantities and slot reservations in their source services. Search can display estimated price and pickup availability. Checkout validates the exact SKU, stock, delivery or pickup slot, and applicable offer before committing.

## Workloads to add

| Change or query | Correctness oracle | Measurement |
|---|---|---|
| Revise a dietary claim on a high-variant family | Only SKUs covered by the label revision enter or leave the eligible set. Counts and recommendation shelves follow. | Writes and bytes per revision, time to visibility across stores. |
| Open or close a chain-wide public offer while a clipped coupon overlaps | Store clock, price precedence and member context predict the price. An unaffected zone and an anonymous basket provide controls. | Fanout, write ACK and read-after-ACK visibility during boundary changes. |
| Search and browse during overlapping placements | Exact positive/excluded terms, category ancestry, store stock and creative requirements select the expected promoted SKU. Organic counts stay fixed. | Candidate count, extra queries per page and end-to-end latency. |
| Scroll an aisle, add a filter, then request alternatives during stock changes | The source join and exact review/label revision agree on SKU membership, each disjunctive count and recommendation eligibility. | Top-K membership, p95 under churn and cross-namespace inconsistency frequency. |
