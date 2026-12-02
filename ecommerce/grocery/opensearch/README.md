# OpenSearch grocery benchmark

The benchmark loads the same USDA store × SKU listings as the [SloopDB scale comparison](../sloop_layouts/README.md). It reuses the release hash check, deterministic six-store assortment and independent source verifier. It creates a new index on each run and leaves that index available for inspection.

## Run

Use Python 3.11+ and an OpenSearch instance where the client can create an index. The measured run used OpenSearch 3.10.1 from Homebrew, a dedicated loopback-only node, local storage, the bundled OpenJDK 25 dependency and a 2 GiB heap. The Homebrew package starts with its own config directory. To reproduce the isolated macOS run, copy it into a temporary directory and start a separate process in a terminal.

```sh
brew install opensearch
os_run=$(mktemp -d)
cp -R "$(brew --prefix)/etc/opensearch" "$os_run/config"
OPENSEARCH_PATH_CONF="$os_run/config" OPENSEARCH_JAVA_OPTS="-Xms2g -Xmx2g" \
  "$(brew --prefix)/opt/opensearch/bin/opensearch" \
  -Ecluster.name=grocery-benchmark -Enode.name=grocery-benchmark-one \
  -Ediscovery.type=single-node \
  -Ehttp.host=127.0.0.1 -Ehttp.port=19402 \
  -Etransport.host=127.0.0.1 -Etransport.port=19403 \
  -Epath.data="$os_run/data" -Epath.logs="$os_run/logs"
```

From `ecommerce/grocery`, point the driver at the [pinned USDA release](../generation/README.md) and the local process. For an authenticated instance, supply an HTTPS endpoint and set `OPENSEARCH_AUTHORIZATION` to the Authorization header value.

```sh
python3 opensearch/bench.py /path/to/branded-120k-20250424 \
  --engine http://127.0.0.1:19402 > opensearch-run.json
```

## Measurement boundaries

- Load starts at index creation and ends after every 500-document bulk request acknowledges and each item succeeds. The index has one primary, zero replicas, request-level translog durability, and automatic refresh disabled during bulk load. [OpenSearch Bulk API](https://docs.opensearch.org/latest/api-reference/document-apis/bulk/)
- Search readiness runs from creation through an explicit refresh, restoration of a one-second background refresh interval, and exact indexed document count. A separate source check verifies every matching SKU, price, stock and category. Lucene can continue merging segments after readiness. [OpenSearch refresh and flush](https://docs.opensearch.org/latest/im-plugin/index-maintenance/)
- Steady query time measures client wall time through JSON decoding for eight serial, warm searches. The query ranks the top 20 and returns an exact total and every category count over the stocked store-local text match. The request cache is disabled. Normal Lucene and OS caching applies. The one-primary index checks that the aggregation omitted zero documents and reports zero count error. The comparison checks hit eligibility and full membership against the source. Each engine supplies its own BM25 ordering.
- Mixed mode shares the same query with one reader during 70 seconds of paced stock and price writes at 10 logical updates per second. Each logical update changes the target branch's stock and both ranged branches' price in one bulk request. These timings include durability and periodic refresh during the workload. ACK duration ends before search visibility. The driver forces a refresh after the window and verifies every matching SKU and both ranged copies of the updated SKU. [OpenSearch translog durability and refresh settings](https://docs.opensearch.org/latest/install-and-configure/configuring-opensearch/index-settings/)

## Recorded 120k run

[Result and source hashes](opensearch-120k.json). OpenSearch build
`8f41a7a09efd4fc25dfb52f8fa392a1bb930c260` (Lucene 10.6.0), OpenJDK
25.0.5.1, macOS 27.2.1 arm64, Apple M5 Max with 18 cores and 64 GiB RAM.
The dedicated instance used local storage and 2 GiB of JVM heap. The
driver and engine shared the machine and used loopback HTTP. Background
machine load was unmeasured. The process started with empty data and
the whole driver took 80.54 s.

All 179,989 listings acknowledged in **7.325 s**. Explicit refresh and
the indexed count gate completed **8.506 s** after the start of ingress.
The first full source check and single top-20 warmup then preceded the
first timed pass. The source oracle confirmed **2,045 stocked cheese
matches across 76 categories**. Every mixed query checked the same
total, exact facets and returned hit fields. The final refreshed view
also matched the expected stock and price.

| Warm loopback search for cheese, 120k USDA SKUs | Completed searches | Client p50 (ms) | Client p95 (ms) |
|---|---:|---:|---:|
| After ingest and one page warmup, no writes | 8 | 14.262 | 15.993 |
| During 700 stock-and-price writes at 10/s | 14,102 | 2.973 | 14.308 |
| After mixed phase and final source verification, no writes | 8 | 4.236 | 7.504 |

The mixed phase acknowledged 700 of 700 logical writes, all inside the
window. Logical write ACK p95 was 29.766 ms. One search straddled the
window end and is excluded from the row. Lucene caches, JVM optimization
and OS cache residency can differ across these phases. Each eight-read
p95 is the slowest of eight samples. The SloopDB timings from the initial
grocery comparison used a debug build. The engine issue tracks the
optimized-build diagnostic separately. [SloopDB issue #9354](https://github.com/skearns64/searchloop-engine/issues/9354)
