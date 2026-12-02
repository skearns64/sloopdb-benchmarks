# Daybreak Market opening assortment and price release

This release adds the store, range, opening inventory and price book exports for the [retailer source model](../model/README.md). It joins the frozen USDA item master and supplier labels by FDC ID. It can be generated without GPU text or a search service.

From `ecommerce/grocery`:

```sh
python3 generation/assortment.py /path/to/branded-120k-20250424 /path/to/assortment-400-stores-20250611
python3 generation/verify_assortment.py /path/to/branded-120k-20250424 /path/to/assortment-400-stores-20250611
```

Use Python 3.10 or later and a new output directory. The default seed is 42 and the snapshot time is June 11, 2025 at 21:00 UTC. A smaller `--stores` value emits the first stores in the same chain. The dataset stays outside Git. The manifest records row counts and SHA-256 for each partition, plus the source and generator hashes.

| Export | Grain and meaning |
|---|---|
| `nodes.csv.gz` | 400 stores and eight distribution centers across eight markets and 20 price zones. Each store has a format, time zone, delivery and pickup policies, and one supplying distribution center. |
| `assortment/{store}.csv.gz` | A dated store × SKU range, with applicable sale modes. National core, regional and format selections overlap. Local additions bring each compact, supermarket or destination store to 22k, 30k or 38k items. |
| `opening_inventory/{store}.csv.gz` | Store × SKU opening balance for one supplying lot. Amounts are counts of retail packages. Sellable stock is on-hand less blocked and safety quantities. The inventory draw gives national-core items more stock and fewer stockouts than local items. |
| `lots/{dc}.csv.gz` | One synthetic opening lot per supplied SKU for each distribution center. The FDC source label stays linked. |
| `price_book.csv.gz` | Dated regular prices in USD cents per package. Store exceptions override zone exceptions, which override the chain price. A price with channel `all` applies to each eligible mode. |
| `answer_key.json` | Sample effective prices and sellable quantities, including overlaps of store, zone and chain prices. |

Seed 42 produces **12,000,000 ranged store × SKU pairs** and 12,000,000 opening inventory balances. All 120,000 SKUs range somewhere in the chain. It has **746,926 stockouts** at the opening snapshot, or 6.22% of ranged pairs, 953,058 opening lots, and 180,000 base and override prices. The files total about 240 MB compressed.

The verifier checks the source and partition hashes, joins every assortment row to its opening balance and supplying lot, checks quantities and location references, and recomputes the sampled effective prices. The layout can support multiple downstream database projections directly from the same release. Geographic coordinates, ranging, prices, and quantities are simulated. This opening snapshot has one lot per ranged item at a store. Subsequent receipts, waste, orders, changing prices and promotion histories belong to the next generation phases. [Retail generation plan](../model/generation.md)
