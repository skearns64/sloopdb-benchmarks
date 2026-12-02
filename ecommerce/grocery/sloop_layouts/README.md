# Market Street search layouts on SloopDB

The [Market Street fixture](../grocery.py) supplies one catalog, store assortment,
stock snapshot and set of active prices to three search projections. The runner
queries the same store-local results and department counts from each projection
and compares them with the raw fixture. Checkout, reservation sequencing and
effective-price calculation remain application responsibilities. The fixture
sets the business clock and materializes availability and active price overrides
at load time.

## Layouts

| Layout | Namespace documents and keys | Store search and department facet | Update considerations |
|---|---|---|---|
| Normalized | **family** keyed by family ID, holding brand, title, department, description and indexed text. **sku** keyed by SKU ID, holding the family reference, sellable-unit metadata and national default price. **state** keyed by store × SKU, holding sellable quantity and the active local price override, when present. | Rank families. Fetch their SKUs with an ID filter. Fetch stocked store state for those SKUs and intersect by SKU in the application. Expand family rank to variants and count departments across the complete joined set. | Family copy changes one searchable document. Default prices and store stock live separately. Three serial calls and two application joins on a nonempty search. |
| SKU catalog + local state | **sku** includes family copy, department, indexed text, pack metadata and national default price. **state** is the same as in the normalized layout. | Rank SKUs, fetch stocked state for those SKUs, intersect in the application and count departments. | Family copy is copied to every variant. Default price and store stock each change one document. Two serial calls and one application join on a nonempty search. |
| Store × SKU listings | **listing** keyed by store × SKU, with catalog copy and indexed text, sellable-unit metadata, sellable quantity and effective price. Persist a listing even when stock goes to zero. | One ranked query with branch and availability filters. An explicit lexical membership filter scopes the native department facet to the search matches. | Stock changes one listing. Family copy changes every ranged variant listing. The projector sends national price changes to listings whose effective price changes and preserves active local overrides. |

The [storefront field map](storefront-fields.md) covers offers, eligibility,
recommendations and richer catalog attributes.

The source owns the ranged store set and price precedence. The denormalized
projector obtains its affected listing IDs from that source. The pilot uses a
local in-memory fixture to compute that set, so its ACK timings start after
fanout selection. The split layouts fetch the default and the active override
separately and calculate the effective price in Python. Their state projection
uses zero as the absent override because the fixture has strictly positive
prices. An assortment that supports free items needs an explicit missing value.
The runner excludes depleted rows from results and counts in all layouts.

The app performs cross-namespace lookups in the split layouts. Independent
namespace reads can see different write generations if an update overlaps a
search. The pilot serializes reads and writes. A live store needs a publication
and consistency policy for the projections and final checkout validation
against inventory and price authorities. Store listings remove the cross-namespace
join on search, but high-fanout edits can still span multiple write batches.

The driver compares exact SKU membership, projected fields and facet counts.
BM25 scores and ordering can differ because the layouts rank families, SKUs or
replicated listings. The driver uses the whole matching set to establish
membership and facets and fails if a leg hits 200 results. A larger trial needs
paging or a store-first candidate strategy for the client joins. Fetching a
global top K and then dropping out-of-stock results can miss eligible local
results, and counting departments from a shopper page can undercount them.
Native facets use the lexical predicate to define membership, independently
of the size of the hits page. In the measured server, a text rank with only
stock and store filters produced counts for the stocked branch population.

## Reproduce

From `ecommerce/grocery`, with Python 3.10+ and a writable SloopDB instance:

```sh
python3 grocery.py /tmp/market-layout-fixture-42 --seed 42
python3 sloop_layouts/compare.py /tmp/market-layout-fixture-42 \
  --engine http://127.0.0.1:41401 --route by-name --iterations 30 > layout-run.json
```

The public by-name routes in the recorded server use
`PUT /v1/namespaces/by-name/{name}` to create and
`:writeDocuments`, `:query` and `:stats` on that same URL. Use
`--route direct` for servers with `/v1/{name}` routing. Set
`SEARCHLOOP_API_KEY` if the server requires credentials. Each invocation
creates six fresh namespaced projections under a random prefix and leaves
them on the instance. The JSON output records the prefix and fixture hashes.
Use a disposable writable instance.

`compare.py` contains the complete schema declarations and request bodies.
Every mutation uses an explicit durable write. Stock and price use
attribute `patch`; this public operation preserves indexed text and cannot
edit it, so the copy change uses full `upsert`. The driver updates and verifies
these four cases, then restores the starting values:

- Reserve the last promoted white corn tortilla pack at Elm. Elm loses the
  listing and its facet count drops; Lake retains its listing and counts.
- Add a unique searchable token to one family's description. All stores and
  both sellable variants reflect the edit.
- Raise a nationally priced SKU with an active central-zone override. Only Hill's
  effective price changes; Elm and Lake retain their overrides.
- Raise a SKU with no local override. The effective price changes at all three
  stores.

## Pilot measurements

[Recorded run JSON](pilot.json) contains 30 samples per layout and operation
from the seed-42 corpus of 30 families, 55 SKUs, 156 ranged listings and
three branches. The read phase cycles Elm, Lake and Hill, interleaving layout
order after a validated warmup. Each search finds eight stocked tortilla
listings and counts eight in Bakery. Expected rows come from the snapshot,
independent of the SloopDB layouts. All mutation visibility and restoration
checks passed.

SloopDB 0.2.48, revision `3294fab9cda61ff9564cf446fae6acdd68dbac42`,
served the HTTP requests on loopback. The fixture code comes from branch base
`c05af3b7eadc969d9545594ab05d41216ec3ee3f`. Client and server shared an Apple
M5 Max with 18 cores and 64 GiB of RAM running macOS 27.2.1 on arm64.
The exact server build features and background load were unavailable.
The client timed serialization, request and response transfer, parsing,
and any application join or facet computation. The durable-load timer runs
from namespace creation through the last durable load ACK and excludes
fixture projection and stats probes. The full harness took 11.30 seconds.
After load, all six namespaces reported zero live segments and indexed
sequence zero with a positive committed sequence. This is a warm,
searchable-tail pilot. Cold-cache
behavior, sealed index completion, physical storage, object storage, concurrent
throughput and p99 latency were not captured.

### Market Street fixture · stocked tortilla hits and department facet · warm serial client

| Layout | Documents | Durable load (ms) | Median query (ms) | P95 query (ms) | Sum of 30 queries (ms) | HTTP calls per search | Median response body (bytes) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Normalized | 241 | 197.0 | 4.08 | 4.82 | 122.47 | 3 | 3,820 |
| SKU + state | 211 | 125.8 | 2.98 | 3.61 | 91.55 | 2 | 4,050 |
| Store × SKU | 156 | 71.1 | 2.94 | 3.45 | 88.13 | 1 | 3,166 |

### Market Street fixture · durable update ACK · warm serial client

Cells show physical documents written and median client ACK in milliseconds.
Each tested update fits one request. Restore writes and read-after-ACK probes
are outside the ACK boundary. The JSON includes p95 ACK and separately timed
visibility checks.

| Update | Normalized | SKU + state | Store × SKU |
|---|---:|---:|---:|
| Branch stock | 1 doc / 8.00 ms | 1 doc / 7.97 ms | 1 doc / 7.98 ms |
| National family copy | 1 doc / 8.13 ms | 2 docs / 8.38 ms | 6 docs / 8.04 ms |
| National price with central override | 1 doc / 8.12 ms | 1 doc / 8.45 ms | 1 doc / 7.86 ms |
| National price without override | 1 doc / 7.96 ms | 1 doc / 8.08 ms | 3 docs / 8.10 ms |

The serial pilot demonstrates query round trips and write fanout. Every
mutation fits one small batch.

### Market Street fixture · mixed tortilla search and national price edits · warm tail, two clients

```sh
python3 sloop_layouts/compare.py /tmp/market-layout-fixture-42 \
  --engine http://127.0.0.1:41401 --route by-name --iterations 41 --mixed > mixed-run.json
```

The [mixed run JSON](mixed-pilot.json) comes from a separate set of six
fresh namespaces on the same host and SloopDB revision. It runs each layout
in turn with one client searching Elm for stocked tortillas and one client
issuing 41 durable price changes to the stocked SKU `t01-2`. The price
alternates between $5.43 and $5.80, starting from $5.43 and finishing at
$5.80. The search continues while the writer runs. Every completed search
overlapped a durable write interval, and each layout returned both valid prices
while the eight-result membership, other projected fields and department
facet stayed correct. After the last ACK, all three branches returned the
final price for every layout. Each logical price change is one HTTP write.

| Layout | Searches | Search p50 (ms) | Search p95 (ms) | Write ACK p95 (ms) | Durable writes/s | Docs per write | Failures |
|---|---:|---:|---:|---:|---:|---:|---:|
| Normalized | 82 | 3.44 | 5.35 | 8.08 | 126.93 | 1 | 0 |
| SKU + state | 98 | 2.59 | 5.70 | 8.20 | 125.40 | 1 | 0 |
| Store × SKU | 96 | 2.65 | 5.50 | 11.79 | 124.07 | 3 | 0 |

The reported write rate divides ACKs by the writer interval, from the
first timed request through the last ACK. The full harness took 1.49 seconds.
Warmup touches each branch before measurement. Post-load public stats showed
zero live segments, so this captures concurrent reads and writes on a warm,
searchable tail. This is one short observation per layout on a shared host.
The sample counts and workload boundaries differ from the serial experiment.
Sustained or sealed-index throughput and a latency ranking are unresolved.

## Scaling to the full product pool

Generate and verify the pinned [120,000-GTIN USDA release](../generation/README.md)
once. Treat it as the buying pool. Build a versioned assortment that joins
stable retailer SKU and family IDs to selected GTINs and supplements branded
foods with fresh, private-label and non-food items. Use dated branch ranges
from the [retail generation plan](../model/generation.md), with a shared core
and format, regional and seasonal overlays, plus time-stamped stock events and
national and local price rules. Feed the same frozen snapshot and replay log
to every projection. Start with the connected 500-SKU slice, then grow toward
30,000 ranged items per branch from the same data contract. Measure end-to-end
local top-K recall against a reference join, full-population facets, update
fanout and visibility lag, then repeat with sealed namespaces and realistic
concurrent shopper and inventory traffic.

## USDA retailer-scale driver

[scale.py](scale.py) uses the pinned full release as a separate comparison
from the Market Street pilot. Python 3.11+ checks both input hashes against the
release manifest and joins the retail item master to supplier labels on the
FDC ID. Search uses USDA product titles and the supplier's declared category.
The source has no declared family IDs, so each observed SKU is its own
family. The experiment uses deterministic synthetic assortment, prices and
stock. A seed-42 hash assigns each SKU to a primary branch, and approximately
half also range at a second branch. Six branches share the same record set
and stock/price facts across all three layouts.

From `ecommerce/grocery`:

```sh
python3 sloop_layouts/scale.py /Users/steve/code/sloopdb-benchmarks-data/grocery/branded-120k-20250424 \
  --engine http://127.0.0.1:41401 --route by-name --reads 8 --updates 15 \
  --deadline-seconds 600 > retailer-scale.json
```

The command creates six fresh namespaces, sends at most 500 documents per
durable load request by default, and leaves those namespaces on the instance.
Each HTTP operation has a 20-second socket timeout, and the driver checks the
shared run budget between operations. Any load or correctness failure returns
nonzero and prints partial evidence. For a bounded reproduction, add
`--skus 4000 --reads 1 --updates 3`. The default query searches branch 0 for
stocked items with the lexical term `cheese`. Add `--category` to filter the
USDA category facet by an exact value.

Each layout returns a ranked page of up to 20 stocked SKUs and exact counts
for the USDA categories in the complete lexical match population. The
listing layout can ask for both in one native query. The split layouts use
ranked catalog lookups and client joins to filter branch stock and compute the
facet before truncating their page. The driver traverses disjoint hash shard
ranges, splitting whenever a result reaches the 200-hit request cap, and
fetches SKU and store-state rows in chunks of at most 96 IDs. It fails
explicitly if one smallest shard still reaches its cap or if a native facet
reaches the requested 300-bucket limit. It verifies full membership and
projected fields before timing against a computation from the USDA-backed
source, plus page membership, cardinality and facet counts on every timed
read. The exercise does not judge relevance or compare BM25 score values
across layouts.

The mixed phase overlaps one reader with one client repeatedly modifying one
stocked retail SKU. The writer varies its available units at the selected
branch and its default price at each ranged branch. One logical write is
two durable ACKs in the split layouts and one durable listing batch in the
denormalized layout. Both stock values remain positive, so the expected
membership and facet counts are stable. A concurrent read of the split
namespaces can observe the two attributes at different generations. The
final full source check requires the last expected values after the writer
finishes. The recorded logical update rate includes both writes where needed.

### 120,000 USDA SKUs · stocked cheese search and complete USDA-category facet · warm loopback

The [recorded run](scale-120k.json) used the command above on an Apple M5 Max
with 18 cores and 64 GiB of RAM, macOS 27.2.1 arm64, and local SloopDB
0.2.48 revision `3294fab9cda61ff9564cf446fae6acdd68dbac42`. Each layout
indexed the same 120,000 SKUs and 179,989 ranged store × SKU pairs.
Branch 0's source calculation found 2,045 stocked lexical matches across
76 USDA categories. All three layouts agreed with that calculation, then
passed steady page checks and final stock-and-price validation. The run took
386.21 seconds. Load times include namespace creation, durable ACKs and the
post-load stats probes.

| Layout | Durable documents | Load (s) | HTTP calls per search | Steady p50 (ms) | Steady p95 (ms) |
|---|---:|---:|---:|---:|---:|
| Normalized | 419,989 | 9.03 | 297 | 19,901.09 | 23,275.00 |
| SKU + state | 299,989 | 6.63 | 212 | 11,869.73 | 11,940.42 |
| Store × SKU | 179,989 | 5.07 | 1 | 190.56 | 195.98 |

| Layout | Mixed searches | Mixed search (ms) | Logical update ACK p95 (ms) | Logical updates/s | Failures |
|---|---:|---:|---:|---:|---:|
| Normalized | 1 | 19,483.34 | 49.67 | 57.62 | 0 |
| SKU + state | 1 | 12,570.02 | 46.49 | 55.40 | 0 |
| Store × SKU | 1 | 188.33 | 35.31 | 101.01 | 0 |

The steady phase sampled eight reads per layout. Its cost includes exhaustive
catalog membership and client-side store joins for the two split designs.
The listing design pushes store, stock and lexical membership into the same
ranked query and lets SloopDB count the complete facet population. The
measured split strategy is one client implementation and does not establish
the best possible latency for every split design. The 15-write burst yielded
one overlapping search per layout. That provides a contention and
correctness observation with insufficient samples for mixed-read percentiles.
Post-load namespace stats showed different mixtures of sealed segments and
searchable WAL tails, and no layout reported optimized readiness. Background
load, cold and fully sealed performance, physical storage, concurrent reader
scaling and relevance were not measured.

### Sustained update probe on the same 120,000-SKU namespaces

The paced probe reuses only the six disposable namespaces named by the
[successful scale evidence](scale-120k.json). It verifies the server identity,
source manifest and complete source-backed search result before timing each
layout. Run from `ecommerce/grocery` while those namespaces still exist:

```sh
python3 sloop_layouts/sustained.py \
  /Users/steve/code/sloopdb-benchmarks-data/grocery/branded-120k-20250424 \
  sloop_layouts/scale-120k.json --engine http://127.0.0.1:41401 \
  --seconds 70 --rate 10 > retailer-scale-sustained.json
```

For each layout, one reader starts searches during the 70-second scheduled
window and one writer alternates the same SKU's branch stock and price with a
target of 10 logical updates per second. The probe records the start, end and
latency of each search and flags searches that finish after the window. Each
split layout sends two durable requests per logical update. The listing
layout sends one durable batch. A full post-window check verifies the result
of the last acknowledged write, then the driver restores and verifies the
pre-probe values if the acknowledged count changed the final state.

The [recorded sustained probe](scale-sustained.json) ran for 312.92 seconds
including the source checks and final straddling searches. Each layout
acknowledged 700 logical updates with zero errors and passed the full
source-backed pre- and post-window checks. Search ranges below include
only requests that started and finished in the 70-second window.

| Layout | Logical updates/s | Write ACK p95 (ms) | Searches finished inside | Searches straddling the end | Inside-window search range (ms) |
|---|---:|---:|---:|---:|---:|
| Normalized | 10.00 | 18.63 | 3 | 1 | 21,799–22,181 |
| SKU + state | 10.00 | 22.52 | 4 | 1 | 13,687–15,085 |
| Store × SKU | 10.00 | 13.97 | 336 | 1 | 189–251 |

These are warm, local observations at one offered writer rate. The split
read sample counts are too small for latency percentiles. The probe does
not establish a saturation rate or fully sealed index behavior.
