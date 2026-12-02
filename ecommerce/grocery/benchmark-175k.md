# Daybreak 175,000-product search and update workload

Both engines use the pinned USDA source release and the frozen Gemma editorial release. The catalog preserves the original 120,000 item identities. The ingestion drivers verify the catalog and description checksums, then join descriptions by FDC ID, retailer SKU and GTIN. They tokenize the title plus description in the same way before indexing. Each engine supplies its own BM25 scoring and ordering.

The search fixture deterministically assigns a SKU to one or two of six simulated stores. The query asks for the top 20 stocked matches for **cheese** at store 0 and exact counts across all matching USDA categories. The source oracle verifies complete membership and hit fields before and after the sustained window. It also verifies the result page and facet counts on every timed read. This workload uses a separate six-store projection from the 400-store opening inventory release.

## Reproduce

Create fresh disposable local SloopDB and OpenSearch servers. The recorded run uses SloopDB's flat namespace API, OpenSearch with one primary and zero replicas, and separate runs on the same host. Use Python 3.11 or later. From `ecommerce/grocery`:

```sh
release=/path/to/branded-175k-20250424
editorial=/path/to/gemma-175k-20250424
python3 sloop_layouts/scale.py "$release" --descriptions "$editorial" \
  --engine http://127.0.0.1:41853 --route direct --skus 175000 \
  --optimize --warmups 3 --reads 8 --updates 0 --deadline-seconds 720 \
  > sloop-steady.json
python3 sloop_layouts/sustained.py "$release" sloop-steady.json \
  --descriptions "$editorial" --engine http://127.0.0.1:41853 \
  --seconds 70 --rate 10 > sloop-sustained.json
python3 opensearch/bench.py "$release" --descriptions "$editorial" \
  --engine http://127.0.0.1:19402 --skus 175000 --warmups 3 --reads 8 \
  --seconds 70 --rate 10 > opensearch.json
```

The SloopDB timing starts once each namespace reports one optimized segment. OpenSearch explicitly refreshes and checks the indexed count, then retains the one-second refresh interval during writes. Each sustained window has one sequential reader and one writer sending 10 logical price and stock updates per second for 70 seconds. The two split SloopDB schemas make two durable requests per logical update. The denormalized listing schemas batch both ranged copies in one request. Write latency is time to durable acknowledgement. Search visibility lag is outside this workload.

## Recorded results

[Benchmark results and source hashes](benchmark-175k.json). The December 2 run used an Apple M5 Max with 18 cores and 64 GiB of RAM, macOS 27.2.1, local storage, and loopback HTTP. The SloopDB 0.2.50 release binary at `83545321c54497037bb20112386a176afa667274` includes the recent exact facet optimizations. OpenSearch 3.10.1 used Lucene 10.6.0 and a dedicated JVM with a 2 GiB heap. The two runs took place sequentially. Host load averages changed across phases and are recorded in the evidence.

The listing mappings loaded 262,381 store × SKU documents each. The normalized and SKU + state mappings loaded 612,381 and 437,381 documents respectively. The complete source check found **4,643 stocked matches and 107 category buckets**. All four mappings verified the same counts and passed the closing stock and price check.

| Layout | HTTP calls per ranked and faceted search | Steady median, ms | Mixed p50, ms | Mixed p95, ms | Searches completed in 70 s | Durable update ACK p95, ms |
|---|---:|---:|---:|---:|---:|---:|
| SloopDB normalized | 645 | 1,163.38 | 1,201.00 | 1,427.02 | 57 | 19.65 |
| SloopDB SKU + store state | 450 | 859.79 | 941.36 | 1,443.21 | 71 | 15.93 |
| SloopDB store × SKU | 1 | 2.87 | 3.16 | 3.76 | 18,944 | 6.32 |
| OpenSearch store × SKU | 1 | 5.16 | 1.21 | 2.41 | 52,327 | 11.08 |

Each mapping acknowledged **700 logical updates**. The steady figures time eight reads after three warmups and source verification. The mixed figures count searches that completed entirely inside the configured interval. The OpenSearch steady and mixed phases encountered different amounts of JVM warmup. Both engines started their search phase with one segment per namespace or primary shard. OpenSearch refreshed during the writer window and SloopDB served updates through its searchable tail. The fixture, lexical corpus and SloopDB revision differ from the original title-only 120k benchmark.
