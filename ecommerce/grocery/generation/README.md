# Product population and writing pilot

The first full-size product pool contains **120,000 distinct US branded food GTINs**, their USDA source label rows and **1,645,939 nutrient observations** across 227 populated source categories. The four files total 180,660,302 bytes. This is a pool from which a buyer can build a plausible chain assortment. Candy contributes 6,251 products; treating the pool as a ready-made supermarket range would substantially distort the assortment.

## Rebuild the raw product pool

Use Python 3.10+ and the April 2025 USDA Branded CSV archive. Run from the grocery folder. Generating and checking the tables needs neither inference nor a database service. The archive and generated payloads belong in the data directory outside the Git checkout. [USDA downloads](https://fdc.nal.usda.gov/download-datasets/) · [USDA FoodData Central, CC0](https://fdc.nal.usda.gov/)

```sh
curl -fL https://fdc.nal.usda.gov/fdc-datasets/FoodData_Central_branded_food_csv_2025-04-24.zip \
  -o grocery-fdc-branded-20250424.zip
python3 generation/products.py grocery-fdc-branded-20250424.zip branded-120k --count 120000
python3 generation/verify.py branded-120k
```

[Release manifest and file hashes](branded-120k-manifest.json). The generator consumes the two linked USDA food files, food nutrient values and nutrient dictionary. It preserves original GTIN strings and ingredient, brand, nutrient and packaging fields. It selects the latest available US record by normalized check-digit-valid GTIN (then FDC ID for ties), excludes items discontinued by the cutoff, and selects reproducibly from 426,626 eligible codes using a seeded hash. The retailer-assigned item number is synthetic. Publication history remains in the pinned upstream archive. Replacing the source release is an explicit version change.

The verifier checks file digests, counts, unique identities, label coverage and every nutrient join. Missing fields are meaningful: **13,326** records lack a package-weight field, **5,451** lack a brand name, **629** lack an ingredient statement. Preserve unknowns; supplier evidence or a verified label panel can fill them. Keep brand owner distinct from brand. A nutrient observation refers to a source food/revision and nutrient ID; use USDA's documented basis when converting it to a displayed serving value.

## Generate commercial records linked to real product identities

Run `python3 generation/campaigns.py branded-120k weekly-commercial`. At seed 42 it emits a simulated weekly circular for 32 items in eight aisles, 16 checkout incentives and 24 separately scheduled placements. It links retailer item IDs to the source release and emits category paths, item/flight windows, eligible stores and modes, search phrases and exclusions, exact product-name triggers, category placements, bid/budget and required coupons. Include the special case where a sponsored item has its regular price and a separate public deal has no flight. These invented bookings and prices imply no actual brand participation. The [trading example](../model/README.md) also supplies a coupon clip and a POS redemption. Store-wide inventory and till histories are later generation stages.

The [400-store opening release](assortment.md) projects this frozen item master into retailer-native store, assortment, lot, inventory and price exports. Generate and verify all 12 million store × SKU ranges independently of the editorial run.

## Turn the pool into a retailer's catalog

| Product field or department | How to populate it | What qualifies for release |
|---|---|---|
| Packaged food and beverages | Select source records to department/leaf quotas; tier national, regional and private brands; review retailer and foodservice channels. Preserve per-item FDC IDs and GTINs. | Buyer reviews top categories and representative shelves. Where several records might be variants, group only with established brand/line/flavor and pack evidence. Unresolved items remain separate. |
| Fresh, weighted and prepared goods | Use department-specific item sheets for produce PLUs, meat cuts, seafood, bulk bins, deli prep and bakery batches. Model order increment, inventory unit, weight variation, shelf life, yield and recipes. | Example picks reconcile estimated count/weight to actual receipt. Batch inputs trace to sellable output lots. |
| General merchandise | Create separate supplier catalogs for household, baby, pet, health/personal care and seasonal goods. Use category-appropriate typed attributes (load count, diaper size, pet life stage). | Food-only fields can be inapplicable. Price comparisons respect pack counts, dimensions and units. |
| Photos and labels | Ingest supplier-authorized packshots with SKU/label revision, rights and expiry. Commission imagery for fictional private label. | Front/side/back roles, alt text and missing-image state work in the storefront; ingredient panels remain source evidence. |
| Names, descriptions, reviews and queries | Keep the supplier name and original copy. Generate optional editorial candidates at family level, with variant-specific exceptions. Generate reviews from synthetic fulfilled orders; generate held-out queries separately. | Only reviewed copy enters a display release. Label, price, stock, sponsorship and verified-purchase facts always come from the appropriate source. |
| Local facts and commercial activity | Buyers and operations supply category quotas, dated assortments, costs, prices, supplier events, campaigns, redemption and stock histories. Follow the linked trading-data generation stages. | Local coverage, price, unit, discount, lot, stock, promise and receipt answers reconcile before any database mapping starts. [Trading-data generation plan](../model/generation.md) |

The 120k final retailer assortment can therefore use fewer than 120k of the current branded-food candidates, freeing space for fresh, private-label and non-food lines. Start with the 500-SKU connected slice in the trading plan to settle category weights, data quality, operational joins and the storefront brief.

## Local and hosted writing test

We ran the same checkpoint, `gemma-4-12b-it-qat-q4_0.gguf`, on the Radeon AI PRO R9700 and RTX 5060 Ti 16 GB. The model file SHA-256 was `93567e57a8fe10b23569b9d9ec38cd005deedf71e29477c421a4b83f418a538b`. The CUDA serving image was `ghcr.io/ggml-org/llama.cpp@sha256:4e6f259ed676341a95570fec504ca9d7402ae3fd265c3470afe7f7261112d0bb`, with full layer offload, context 4096 and one slot. The NVIDIA worker showed roughly 7.3 GiB of GPU process memory in use. The hosted comparator was `deepseek/deepseek-v4.1-flash-1017` through OpenRouter. Each worker ran sequential requests against a warm service, temperature 0.3, at most 256 completion tokens and one content retry. Dates and amounts below are observations from December 1, 2026. The samples are small.

| Input | Worker | Passed automated checks | Requests | End-to-end seconds | Reported API cost |
|---|---|---:|---:|---:|---:|
| 12 selected grocery and household briefs | Gemma / Radeon | 12 | 12 | 8.74 | Local |
| Same 12 | Gemma / RTX | 12 | 12 | 8.32 | Local |
| Same 12 | DeepSeek via OpenRouter | 12 | 12 | 6.48 | $0.000387634 |
| 24 USDA records, distinct source categories | Gemma / Radeon | 23 | 26 | 19.03 | Local |
| Same 24 | Gemma / RTX | 22 | 27 | 21.79 | Local |
| Same 24 | DeepSeek via OpenRouter | 24 | 24 | 19.10 | $0.001244238 |

[Paired outputs](editorial-comparison.jsonl) · [Grocery and household inputs](pilot-briefs.jsonl) · [USDA inputs](pilot-usda.jsonl). The first untuned local brief elicited unsupported freshness and sesame placement claims; the revised brief reduced those errors. All three writers produced text needing editorial judgment. One local output suggested serving spicy chicken wings frozen, and the hosted writer described a sandwich as ready to eat. The automated tests cover shape, length and selected disallowed claims. Do not publish based on those checks alone.

**Economics.** The 36 hosted comparisons cost **$0.001631872** in total. Straight-line extrapolation from the real-food sample gives roughly **14 hours** to attempt 120k one-sentence descriptions with both local GPUs continuously available, or **$6.22** at the hosted trial's usage and rates. These estimates cover the short editorial field only. Shared-host availability, longer label text, images, long-form copy, reviews, manual review and rejected outputs change the economics. We have not established a quality winner on this small sample.

## Generate candidates, then freeze accepted copy

```sh
python3 generation/editorial.py generation/pilot-usda.jsonl candidates-amd \
  --endpoint "$LOCAL_GEMMA_URL" --model "$LOCAL_GEMMA_MODEL" --limit 24
python3 generation/editorial.py branded-120k candidates-worker-0 \
  --endpoint "$LOCAL_GEMMA_URL" --model "$LOCAL_GEMMA_MODEL" --shard 0 --shards 2 --limit 250
```

Assign the RTX worker shard 1 of 2. The shard key is stable across workers. Give each worker its own output directory, one writer per shard. Rerunning skips completed candidates and logged content rejections; unfinished items resume. Freeze the model file digest, serving build, prompt and accepted output artifacts for each display release. A future revision should reuse an accepted family description when the relevant facts are identical. The current writer handles one record at a time.

For a bounded hosted comparison, set `OPENROUTER_API_KEY` via the launching environment. A dotenv runner can inject it into the child process. `editorial.py` attaches that key only for the exact OpenRouter API base. Keep the key, environment contents and local paths out of logs and release artifacts.

```sh
dotenv -f "$ENV_FILE" run -- python3 generation/editorial.py generation/pilot-usda.jsonl candidates-hosted \
  --endpoint https://openrouter.ai/api/v1 --model deepseek/deepseek-v4.1-flash-1017 --limit 24
```

**Scale-up decision.** First sample 500 products stratified by department, brand tier, missingness, private label, prep sensitivity and confusable variants. Have reviewers score paired, blinded candidates for correct identity, unsupported claims, usefulness and duplication. Return exact counts of publishable, edit-needed and reject by task. Prefer the two local workers for short copy when quality holds; route difficult records to a hosted writer only where measured acceptance or turnaround justifies it. A factual gap goes back to the vendor or remains unknown. Further generation is optional for products with adequate existing copy.

## Full local-GPU description run

`bulk_copy.py` writes one short factual description per selected FDC product. The live release uses the same 12B Gemma checkpoint on both GPU workers. The model sees the supplier's product name, brand, category and a bounded ingredient excerpt. The brief omits restricted marketing claims and excludes preparation and serving advice. Original source records retain all their fields.

```sh
python3 generation/bulk_copy.py prepare branded-120k work
# Run each command on the corresponding GPU host, with its local service URL and served model ID.
python3 generation/bulk_copy.py write work/amd.jsonl amd-output --endpoint "$AMD_URL" --model "$AMD_MODEL" --parallel 4
python3 generation/bulk_copy.py write work/cuda.jsonl cuda-output --endpoint "$CUDA_URL" --model "$CUDA_MODEL" --parallel 16
# After copying both finished shard files back to the release host:
python3 generation/bulk_copy.py assemble branded-120k gemma-120k amd-output/descriptions.jsonl cuda-output/descriptions.jsonl
```

Each worker requires a loopback endpoint. Its append-only JSONL checkpoint lets the same command resume after an interruption. Invalid responses are retried, unresolved IDs remain eligible on the next pass, and a shard publishes only with full coverage. The final assembler checks every FDC ID, GTIN and retailer item against the frozen input; it rejects duplicate, missing and structurally invalid descriptions. The output is a separate editorial JSONL file plus a release manifest. The text is machine-generated and automatically screened. Supplier records remain the authority on ingredients, dietary claims and package information.
