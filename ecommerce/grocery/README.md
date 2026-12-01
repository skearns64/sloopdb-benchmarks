# Market Street Grocery

A shopper wants gluten-free tacos for four, a grocery subtotal under $11 and pickup by 6 pm. Elm Street has one sellable package of the promoted white corn tortillas. Reserve it and the basket switches to yellow corn tortillas. A cheaper flour tortilla and a blue corn tortilla with an unknown gluten label are on the same shelf. Neither qualifies. Switch to Lake Avenue to see the original offer at another store.

The [retailer's source data model](model/README.md) defines the larger dataset, including supplier feeds, retail media, offers, loyalty, fulfillment and POS. The [generation plan](model/generation.md) sizes and sequences a common raw release for future storefront and database experiments.

The [120,000-product source release and writing comparison](generation/README.md) include reproducible USDA extraction, source validation, and GPU/hosted pilot results.

## Run the pilot

From this directory, with Python 3.10 or later:

```sh
python3 grocery.py snapshot
python3 check.py snapshot
python3 demo.py snapshot
```

Open **http://127.0.0.1:8097**. The default demo runs against an in-memory local reference. The snapshot is immutable. Restarting rewinds the shared demo timeline. Change the seed with `--seed N` and a new output directory to vary non-scenario assortment and stock.

For the SloopDB-backed storefront, start the engine with a writable data root, then run the following commands with separate unused namespace names. The demo and check create their own namespaces. Set `SEARCHLOOP_API_KEY` when the server requires authentication. The namespace remains on that server after the session ends.

```sh
python3 check.py snapshot --engine http://127.0.0.1:8080 --namespace grocery-check-01
python3 demo.py snapshot --engine http://127.0.0.1:8080 --namespace grocery-demo-01
```

The adapter projects each ranged SKU × store into one document, writes changed documents with `:writeDocuments`, and retrieves matches and basket candidates with `:query`. Free text uses the engine's text ranker. The pilot retrieves up to 100 candidates for a branch and assembles the basket in Python; the pilot has fewer than 100 listings at every branch. Store-local candidate retrieval with pagination or per-role queries is needed for the retailer-scale version. Slot capacity and the business clock are simulated locally.

## What the data looks like

H-E-B reported 460 stores in Texas and Mexico, and describes both curbside and home delivery. FMI reports that a supermarket averaged 33,248 items in 2025. Kroger’s pickup terms describe substitutions, loyalty discounts and charging for the actual weight packed. Those observations motivate a regional chain with different assortments, prices, inventory and promises for the same search. [H-E-B store example](https://newsroom.heb.com/h-e-b-celebrates-the-grand-reopening-of-its-newly-remodeled-hancock-center-store/) · [FMI industry facts](https://www.fmi.org/our-research/food-industry-facts) · [Kroger fulfillment terms](https://www.kroger.com/i/terms/pickup-and-delivery)

| Population | Runnable pilot | Proposed retailer-scale fixture |
|---|---:|---:|
| Stores / price zones | 3 / 2 | 400 / 20 |
| Product families / sellable SKUs | 30 / 55 | 50,000 / 120,000 |
| Ranged SKU × store records | 156 at seed 42 | 12M, averaging 30,000 per store |
| Customer reviews | 30 | 2M, including rating-only records |
| Search queries | 30 synthetic examples | 1,000 independently judged queries plus session-based workload |
| Pickup slots | 1 per store | 134,400 over a rolling week at 48 slots per store-day |

The right column is a design target. The pilot is intentionally concentrated on one basket and its plausible substitutes. All shopper-facing products, prices, dietary labels, reviews and stock in the demo are fictional.

| Table | Grain and meaning |
|---|---|
| `families`, `skus` | Brand, title, category, recipe role and family description. Variants carry net quantity, unit, ingredients, declared allergens and yes/no/unknown gluten label. Each pack size resolves to a separate SKU. |
| `stores`, `inventory` | Store, zone and timezone; one inventory record per ranged store/SKU. Sellable stock is on-hand less reservations and safety stock, floored at zero. Stock for loose goods is in grams; packaged goods are counted in packs. An absent pair is outside the assortment. |
| `offers` | SKU × scope × half-open time interval. An active zone sale overrides the national price. Integer cents per pack or per kilogram. The basket buys enough complete packs or the requested weight, then rounds each line to cents. |
| `reviews`, `queries` | SKU-linked synthetic reviews and family-linked example searches. The family link records the writing brief; independent judgments are needed to score ranking quality. |
| `slots`, `events` | Branch pickup deadline and remaining capacity; ordered inventory after-states with per-key sequence, plus a clock event. Duplicate and stale deliveries have no effect on current stock. |

The full fixture should add standard UPC/PLU identifiers, private labels and regional brands, evolving ingredient panels, seasonal produce, cold-chain fulfillment, batch expiry and spoilage, loyalty and multibuy offers, weighted checkout adjustments and delivery service areas. Generate a common assortment plus regional and format-specific items. Correlate demand, stock depth, review counts and stockout frequency. Model morning delivery receipts, evening pickup demand and weekly promotion changes. Measure distributions on an intermediate snapshot before generating 12M rows.

## Public data and generated text

[usda-sample.jsonl](usda-sample.jsonl) contains three real branded corn tortilla records from USDA FoodData Central. The rows preserve the original GTIN strings, food IDs, package weights, servings, ingredient text and publication dates. They illustrate real input problems: one serving is expressed in `g`, another in `GRM`, and package weights mix metric and customary units. They are a separate seed sample. A public product record has no store-level promise, and a corn ingredient list is insufficient to set a gluten-free label.

The sample came from the USDA Branded search for `corn tortillas`, page size 3, December 1, 2026. For expansion use a dated Branded download, preserve its checksum, retain revisions by FDC ID and select the as-of revision per GTIN. Normalize unit aliases separately from package parsing and carry unknown values through. Inventory, prices, loyalty, review activity and fulfillment remain synthetic. USDA publishes FoodData Central under CC0. [USDA source and terms](https://fdc.nal.usda.gov/) · [Versioned downloads](https://fdc.nal.usda.gov/download-datasets/)

The generator joins [products.tsv](products.tsv) to a frozen [Gemma text pack](copy.jsonl) by family ID. The local Gemma 4 12B IT QAT Q4_0 model wrote the 30 descriptions, 30 reviews and 30 example searches. The snapshot manifest records row counts and per-table SHA-256 hashes. A normal rebuild consumes the frozen text without inference. To author a candidate replacement, point the writer at a local OpenAI-compatible endpoint and supply its served model ID:

```sh
python3 write_copy.py candidate.jsonl --endpoint http://127.0.0.1:8000/v1 --model "$LOCAL_GEMMA_MODEL"
```

Inspect text against the SKU facts before replacing the frozen pack. The writer checks output shape and selected unsupported claims. Its prompt and product inputs key a local resume cache. The sample skews toward positive reviews and short item-name queries. Expand the briefs and evaluate held-out project, budget and substitution queries before using generated prose for a relevance benchmark.

## Correctness scenario

The recipe uses 12 tortillas, 425 g beans, 450 g salsa and an estimated 500 g of avocado. The latter costs $2.50 at $4.99/kg. Prices exclude taxes and fees. In this fixture all branches use Central time on June 11, 2025.

| Elm Street event | Tortilla choice | Estimated basket | Pickup by 6 |
|---|---|---:|---|
| Opening, 4 pm | White corn, sale | $9.27 | Yes |
| Reserve last sellable pack | Yellow corn | $10.07 | Yes |
| Duplicate reservation, then stale stock count | Yellow corn | $10.07 | Yes |
| Receive 12 packs | White corn, sale | $9.27 | Yes |
| Advance to 5 pm; sale ends and Elm cutoff passes | White corn, regular price | $9.57 | Closed |

Lake Avenue retains its white corn stock throughout, shares the zone sale and still accepts pickup at 5 pm. Hill Market is in a different price zone. The checker covers 18 store/state combinations, rejects unknown-label substitutes and, in engine mode, checks every returned listing against the source calculation plus one ranked product lookup. It emits individual client query timings for debugging. Retailer-scale throughput, tail latency under churn and judged relevance are future benchmark workloads.
