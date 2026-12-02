"""Benchmark OpenSearch on the same USDA store listings as SloopDB scale.py."""

import argparse
import json
import math
import os
import platform
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from threading import Barrier, Event
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sloop_layouts"))
from scale import (
    CATALOG,
    FACET_LIMIT,
    STORES,
    TOKEN,
    TOP,
    chunks,
    editorial_manifest,
    source,
    verify,
)

FIELDS = (*CATALOG, "available", "cents")
TIMEOUT = 20


def dump(value):
    return json.dumps(value, separators=(",", ":"))


class OpenSearch:
    def __init__(self, base, index):
        self.base = base.rstrip("/")
        self.index = "/" + index
        self.authorization = os.getenv("OPENSEARCH_AUTHORIZATION")

    def call(self, path, method="GET", body=None):
        headers = {"Accept": "application/json"}
        if self.authorization:
            headers["Authorization"] = self.authorization
        if isinstance(body, bytes):
            headers["Content-Type"] = "application/x-ndjson"
        elif body is not None:
            headers["Content-Type"] = "application/json"
            body = dump(body).encode()
        req = Request(self.base + path, body, headers, method=method)
        try:
            with urlopen(req, timeout=TIMEOUT) as response:
                return json.load(response)
        except HTTPError as exc:
            detail = exc.read(768).decode("utf-8", "replace")
            raise RuntimeError(f"{method} {path}: HTTP {exc.code}: {detail}") from exc

    def bulk(self, action, docs):
        lines = []
        for identifier, doc in docs:
            lines.append(dump({action: {"_id": identifier}}))
            lines.append(dump(doc))
        result = self.call(
            self.index + "/_bulk?refresh=false&wait_for_active_shards=1",
            "POST",
            ("\n".join(lines) + "\n").encode(),
        )
        if result["errors"]:
            errors = (
                item[action] for item in result["items"] if "error" in item[action]
            )
            raise RuntimeError(f"Bulk {action} failed: {next(errors)}")
        if len(result["items"]) != len(docs):
            raise RuntimeError("Incomplete bulk acknowledgement")

    def search(self, args, size):
        filters = [{"term": {"store": args.store}}, {"range": {"available": {"gt": 0}}}]
        if args.category:
            filters.append({"term": {"department": args.category}})
        body = {
            "size": size,
            "track_total_hits": True,
            "query": {
                "bool": {"must": [{"match": {"text": args.term}}], "filter": filters}
            },
            "sort": [{"_score": "desc"}, {"sku": "asc"}],
            "_source": list(FIELDS),
        }
        body["aggs"] = {
            "department": {"terms": {"field": "department", "size": FACET_LIMIT}}
        }
        response = self.call(
            self.index
            + "/_search?request_cache=false&allow_partial_search_results=false",
            "POST",
            body,
        )
        if response["timed_out"] or response["_shards"]["failed"]:
            raise RuntimeError("Incomplete search response")
        total = response["hits"]["total"]
        if total["relation"] != "eq":
            raise RuntimeError("Search did not return an exact total")
        hits = [entry["_source"] for entry in response["hits"]["hits"]]
        agg = response["aggregations"]["department"]
        if agg["doc_count_error_upper_bound"] or agg["sum_other_doc_count"]:
            raise RuntimeError("Category aggregation omitted counts")
        counts = Counter(
            {bucket["key"]: bucket["doc_count"] for bucket in agg["buckets"]}
        )
        return hits, counts, total["value"], response["took"]


def mapping():
    properties = {field: {"type": "keyword"} for field in (*CATALOG, "store")}
    properties.update(
        {field: {"type": "integer"} for field in ("available", "cents", "shard")}
    )
    properties["title"] = {"type": "keyword", "index": False, "doc_values": False}
    properties["text"] = {"type": "text", "analyzer": "whitespace"}
    return {
        "settings": {
            "number_of_shards": 1,
            "number_of_replicas": 0,
            "translog.durability": "request",
            "refresh_interval": "-1",
        },
        "mappings": {"dynamic": "strict", "properties": properties},
    }


def listing_docs(records):
    for fields, text, price, stocks in records:
        for store, quantity in stocks.items():
            yield (
                f"{store}-{fields['sku']}",
                {
                    **fields,
                    "text": text,
                    "store": store,
                    "cents": price,
                    "available": quantity,
                },
            )


def verify_search(client, args, expected, *, full=False, hot=None):
    size = len(expected) if full else TOP
    hits, facets, total, took = client.search(args, size)
    if total != len(expected):
        raise ValueError(f"Exact total was {total}, wanted {len(expected)}")
    if hot:
        baseline = expected[hot]
        legal = {
            (baseline["available"], baseline["cents"]),
            (baseline["available"] + 1, baseline["cents"] + 37),
        }
        for row in hits:
            if row["sku"] == hot and (row["available"], row["cents"]) not in legal:
                raise ValueError(f"Unexpected mixed snapshot for {hot}")
    verify(hits, facets, expected, full=full, hot=hot, allow_variant=hot is not None)
    return hits, took


def summary(samples):
    ordered = sorted(round(ms, 3) for ms in samples)
    if not ordered:
        return {"n": 0}
    return {
        "n": len(ordered),
        "p50_ms": round(median(ordered), 3),
        "p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "max_ms": ordered[-1],
        "sum_ms": round(sum(ordered), 3),
    }


def mixed(client, args, expected, hot, branches):
    ready = Barrier(2, timeout=10)
    stop = Event()
    start = 0.0
    reads, writes = [], []
    baseline = expected[hot]

    def reader():
        ready.wait()
        while not stop.is_set() and (begin := perf_counter()) < start + args.seconds:
            verify_search(client, args, expected, hot=hot)
            end = perf_counter()
            reads.append((begin, end))

    def writer():
        nonlocal start
        start = perf_counter()
        ready.wait()
        try:
            for i in range(args.seconds * args.rate):
                target = start + i / args.rate
                if stop.wait(max(0.0, target - perf_counter())):
                    break
                if perf_counter() >= start + args.seconds:
                    break
                delta = 1 - i % 2
                patches = [
                    (
                        f"{store}-{hot}",
                        {
                            "doc": {
                                "cents": baseline["cents"] + 37 * delta,
                                **(
                                    {"available": baseline["available"] + delta}
                                    if store == args.store
                                    else {}
                                ),
                            }
                        },
                    )
                    for store in branches
                ]
                sent = perf_counter()
                client.bulk("update", patches)
                writes.append((sent, perf_counter(), delta))
            stop.wait(max(0.0, start + args.seconds - perf_counter()))
        finally:
            stop.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(worker) for worker in (reader, writer)]
        try:
            for task in tasks:
                task.result()
        finally:
            stop.set()
    if not writes or not reads:
        raise ValueError(
            "Mixed run requires an acknowledged write and a correctness-checked read"
        )
    refresh_start = perf_counter()
    client.call(client.index + "/_refresh", "POST")
    refresh_ms = (perf_counter() - refresh_start) * 1000
    delta = writes[-1][2]
    after = {
        **expected,
        hot: {
            **baseline,
            "available": baseline["available"] + delta,
            "cents": baseline["cents"] + 37 * delta,
        },
    }
    verify_search(client, args, after, full=True)
    for branch, units in branches.items():
        document = client.call(f"{client.index}/_doc/{branch}-{hot}?realtime=false")[
            "_source"
        ]
        expected_units = units + (delta if branch == args.store else 0)
        if (document["available"], document["cents"]) != (
            expected_units,
            after[hot]["cents"],
        ):
            raise ValueError(f"Final stock or price differs at branch {branch}")
    in_window = [
        1000 * (end - begin) for begin, end in reads if end <= start + args.seconds
    ]
    return {
        "offered_seconds": args.seconds,
        "offered_updates_per_second": args.rate,
        "logical_updates_acked": len(writes),
        "logical_updates_acked_inside": sum(
            end <= start + args.seconds for _, end, _ in writes
        ),
        "readers": 1,
        "writers": 1,
        "read_straddled_end": len(reads) - len(in_window),
        "read_inside_window": summary(in_window),
        "write_ack": summary([1000 * (end - begin) for begin, end, _ in writes]),
        "final_refresh_ms": round(refresh_ms, 3),
        "final_full_search_and_branch_check": True,
        "quiescent_after_mixed": steady(client, args, after),
    }


def steady(client, args, expected):
    timer, server_times = [], []
    for _ in range(args.reads):
        before = perf_counter()
        hits, counts, total, took = client.search(args, TOP)
        timer.append((perf_counter() - before) * 1000)
        server_times.append(took)
        if total != len(expected):
            raise ValueError("Steady query total differs from source")
        verify(hits, counts, expected)
    return {
        "wall": summary(timer),
        "server_took": summary(server_times),
        "top_20": [row["sku"] for row in hits],
    }


def run(args, report):
    editorial = editorial_manifest(args.release, args.descriptions)
    manifest, records, _ = source(args.release, args.skus, args.descriptions, editorial)
    expected = {
        fields["sku"]: {**fields, "available": stocks[args.store], "cents": price}
        for fields, text, price, stocks in records
        if stocks.get(args.store, 0) > 0
        and args.term in text.split()
        and (args.category is None or fields["department"] == args.category)
    }
    if not expected or len(expected) > 10000:
        raise ValueError("Choose a store and term with 1 to 10,000 stocked matches")
    hot = min(expected)
    branches = next(stocks for fields, _, _, stocks in records if fields["sku"] == hot)
    index = "grocery-os-" + uuid4().hex[:10]
    client = OpenSearch(args.engine, index)
    report.update(
        {
            "command": [Path(sys.argv[0]).name, *sys.argv[1:]],
            "index": index,
            "server": client.call("/"),
            "client_platform": platform.platform(),
            "release": manifest,
            "editorial": editorial,
            "warmup_reads": args.warmups,
            "skus": len(records),
            "listing_count": sum(len(stocks) for _, _, _, stocks in records),
            "search": {
                "store": args.store,
                "term": args.term,
                "category": args.category,
                "source_exact_matches": len(expected),
                "source_category_counts": dict(
                    Counter(row["department"] for row in expected.values())
                ),
            },
            "index_config": mapping(),
        }
    )
    start = perf_counter()
    client.call(client.index, "PUT", mapping())
    for batch in chunks(listing_docs(records), args.batch):
        client.bulk("index", batch)
    load = perf_counter()
    client.call(client.index + "/_refresh", "POST")
    client.call(client.index + "/_settings", "PUT", {"index.refresh_interval": "1s"})
    count = client.call(client.index + "/_count")["count"]
    if count != report["listing_count"]:
        raise ValueError(f"Index count was {count}, wanted {report['listing_count']}")
    report.update(
        {
            "durable_load_ms": (load - start) * 1000,
            "refresh_and_count_ready_ms": (perf_counter() - start) * 1000,
        }
    )
    verify_search(client, args, expected, full=True)
    for _ in range(args.warmups):
        verify_search(client, args, expected)
    report["search_segments_before_timing"] = client.call(
        client.index + "/_stats/segments"
    )["_all"]["primaries"]["segments"]["count"]
    report["full_initial_search_verified"] = True
    report["steady"] = steady(client, args, expected)
    report["hot_sku"] = hot
    if args.seconds:
        report["mixed"] = mixed(client, args, expected, hot, branches)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("--engine", default="http://127.0.0.1:19402")
    parser.add_argument("--skus", type=int, default=120000)
    parser.add_argument("--batch", type=int, default=500)
    parser.add_argument("--store", choices=tuple(map(str, range(STORES))), default="0")
    parser.add_argument("--term", default="cheese")
    parser.add_argument("--category")
    parser.add_argument("--reads", type=int, default=8)
    parser.add_argument("--warmups", type=int, default=1)
    parser.add_argument(
        "--descriptions", type=Path, help="verified editorial release directory"
    )
    parser.add_argument("--seconds", type=int, default=70)
    parser.add_argument("--rate", type=int, default=10)
    args = parser.parse_args()
    if TOKEN.fullmatch(args.term) is None:
        parser.error(
            "--term must be one lowercase ASCII word matching the source analyzer"
        )
    if (
        min(args.skus, args.batch, args.reads, args.rate) < 1
        or min(args.seconds, args.warmups) < 0
    ):
        parser.error(
            "Counts, batch size, reads and rate must be positive, and seconds nonnegative"
        )
    report = {}
    try:
        run(args, report)
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        report["failure"] = str(exc)
    print(json.dumps(report, indent=2))
    return int("failure" in report)


if __name__ == "__main__":
    sys.exit(main())
