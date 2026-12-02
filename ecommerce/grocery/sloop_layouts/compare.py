"""Compare three public-API projections of one Market Street snapshot."""

import argparse
import json
import math
import os
import platform
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import copy, deepcopy
from pathlib import Path
from statistics import median
from threading import Barrier, Event
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from grocery import Market

LIMIT = 200
BATCH = 100
TARGET = "t01-1"
UNOVERRIDDEN = "t01-2"
FAMILY = "t01"
BRANCH = "elm"
TERM = "tortillas"
MARKER = "zaffrel"
CATALOG = ("family", "title", "brand", "department", "description")
PACK = ("quantity", "unit", "weighted", "gf_label")
COMMON = (*CATALOG, "sku", *PACK)
SKU = ("family", "sku", *PACK, "base_cents")
LOCAL = ("store", "available", "override_cents")


def document(doc_id, attrs, text=None):
    doc = {"id": doc_id, "attributes": attrs}
    if text is not None:
        doc["text"] = text
    return doc


def catalog_text(attrs):
    return " ".join(
        attrs[key] for key in ("brand", "title", "department", "description")
    )


def eq(field, value):
    return {"eq": {"field": field, "value": value}}


def select(row, fields):
    return {field: row[field] for field in fields}


class Http:
    def __init__(self, base, route, prefix):
        self.base = base.rstrip("/")
        self.prefix = prefix
        self.root = self.base + (
            "/v1/" if route == "direct" else "/v1/namespaces/by-name/"
        )
        self.calls = []

    def call(self, name=None, action="", body=None, method="POST"):
        headers = {"Accept": "application/json"}
        if key := os.getenv("SEARCHLOOP_API_KEY"):
            headers["Authorization"] = "Bearer " + key
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, separators=(",", ":")).encode()
        url = (
            self.base + "/health"
            if name is None
            else self.root + self.prefix + "-" + name + action
        )
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=20) as response:
                raw = response.read()
        except HTTPError as error:
            raise RuntimeError(
                f"{method} {url}: HTTP {error.code} {error.read(1000).decode()}"
            ) from error
        self.calls.append((len(data or b""), len(raw)))
        return json.loads(raw) if raw else {}

    def create(self, name, rows):
        attributes = {
            key: value for row in rows for key, value in row["attributes"].items()
        }
        types = {bool: "bool", int: "uint32", str: "string"}
        fields = {
            key: {"type": types[type(value)], "filterable": True}
            for key, value in attributes.items()
        }
        self.call(name, body={"fields": fields}, method="PUT")

    def write(self, name, operation, rows):
        if not rows:
            raise ValueError(f"Expected at least one document for {name}/{operation}")
        for start in range(0, len(rows), BATCH):
            body = {operation: rows[start : start + BATCH], "durability": "durable"}
            self.call(name, ":writeDocuments", body)

    def query(self, name, fields, filters=(), term="", facet=False):
        body = {
            "rank": {"mode": "text", "query": term} if term else {"mode": "match_all"},
            "limit": LIMIT,
            "projection": {"fields": list(fields)},
        }
        if filters:
            body["filters"] = {"all": list(filters)}
        if facet:
            body["filters"]["all"].append(
                {"text": {"fields": ["text"], "query": term, "operator": "or"}}
            )
            body["aggregations"] = {"terms": [{"field": "department", "limit": 30}]}
        result = self.call(name, ":query", body)
        hits = result["hits"]
        if len(hits) >= LIMIT:
            raise ValueError(
                "A pilot query reached the result cap. Add pagination before scaling."
            )
        if facet:
            return hits, result["aggregations"]
        return hits


class Layout:
    def __init__(self, api, kind, market):
        self.api = api
        self.kind = kind
        families = {row["id"]: row for row in market.families}
        skus = {row["id"]: row for row in market.skus}
        zones = {row["id"]: row["zone"] for row in market.stores}
        prices = {
            (row["sku"], row["zone"]): row["cents"]
            for row in market.offers
            if row["start"] <= market.now < row["end"]
        }
        self.catalog = {
            sku: document(sku, attrs, catalog_text(attrs))
            for sku, row in skus.items()
            for attrs in [
                {
                    **select(families[row["family"]], CATALOG[1:]),
                    **select(row, PACK),
                    "family": row["family"],
                    "sku": sku,
                    "base_cents": prices[sku, "*"],
                }
            ]
        }
        self.families = {
            family: document(family, attrs, catalog_text(attrs))
            for family, row in families.items()
            for attrs in [{**select(row, CATALOG[1:]), "family": family}]
        }
        self.states = {
            row["id"]: document(
                row["id"],
                {
                    **select(row, ("sku", "store", "available")),
                    # Zero is reserved as "no override" in this positive-price fixture.
                    "override_cents": prices.get((row["sku"], zones[row["store"]]), 0),
                },
            )
            for row in market.listings()
        }
        self.listings = {
            doc_id: document(
                doc_id,
                {
                    **select(self.catalog[local["sku"]]["attributes"], COMMON),
                    **select(local, ("store", "available")),
                    "cents": local["override_cents"]
                    or self.catalog[local["sku"]]["attributes"]["base_cents"],
                },
                self.catalog[local["sku"]]["text"],
            )
            for doc_id, state in self.states.items()
            for local in [state["attributes"]]
        }

    def initial(self):
        if self.kind == "normalized":
            return {
                "family": list(self.families.values()),
                "sku": [
                    document(key, select(doc["attributes"], SKU))
                    for key, doc in self.catalog.items()
                ],
                "state": list(self.states.values()),
            }
        if self.kind == "sku":
            return {
                "sku": list(self.catalog.values()),
                "state": list(self.states.values()),
            }
        return {"listing": list(self.listings.values())}

    def search(self, branch, term):
        predicates = (eq("store", branch), {"gt": {"field": "available", "value": 0}})
        if self.kind == "listing":
            hits, native = self.api.query(
                "listing", (*COMMON, "available", "cents"), predicates, term, facet=True
            )
            rows = [hit["fields"] for hit in hits]
            facets = Counter(row["department"] for row in rows)
            return rows, facets, native

        catalog_name, fields = (
            ("family", CATALOG)
            if self.kind == "normalized"
            else ("sku", (*COMMON, "base_cents"))
        )
        ranked = [
            hit["fields"] for hit in self.api.query(catalog_name, fields, term=term)
        ]
        if self.kind == "normalized" and ranked:
            families = {row["family"]: row for row in ranked}
            hits = self.api.query(
                "sku", SKU, ({"in": {"field": "family", "values": list(families)}},)
            )
            products = [
                {**families[hit["fields"]["family"]], **hit["fields"]} for hit in hits
            ]
            position = {key: idx for idx, key in enumerate(families)}
            ranked = sorted(
                products, key=lambda row: (position[row["family"]], row["sku"])
            )
        if not ranked:
            return [], Counter(), None

        ids = [row["sku"] for row in ranked]
        hits = self.api.query(
            "state",
            ("sku", *LOCAL),
            (*predicates, {"in": {"field": "sku", "values": ids}}),
        )
        states = {hit["fields"]["sku"]: hit["fields"] for hit in hits}
        rows = [
            {
                **select(row, COMMON),
                "available": states[row["sku"]]["available"],
                "cents": states[row["sku"]]["override_cents"] or row["base_cents"],
            }
            for row in ranked
            if row["sku"] in states
        ]
        return rows, Counter(row["department"] for row in rows), None

    def stock(self, available):
        target = "listing" if self.kind == "listing" else "state"
        return (
            target,
            "patch",
            [document(f"{BRANCH}-{TARGET}", {"available": available})],
        )

    def copy(self, add_marker):
        mapping, target = {
            "normalized": (self.families, "family"),
            "sku": (self.catalog, "sku"),
            "listing": (self.listings, "listing"),
        }[self.kind]
        rows = []
        for key, value in mapping.items():
            if key == FAMILY or value["attributes"]["family"] == FAMILY:
                doc = deepcopy(value)
                if add_marker:
                    doc["attributes"]["description"] += f" {MARKER}"
                    doc["text"] = catalog_text(doc["attributes"])
                rows.append(doc)
        return target, "upsert", rows

    def price(self, sku, cents):
        if self.kind != "listing":
            return "sku", "patch", [document(sku, {"base_cents": cents})]
        rows = []
        for key, doc in self.listings.items():
            attrs = doc["attributes"]
            if (
                attrs["sku"] == sku
                and not self.states[key]["attributes"]["override_cents"]
            ):
                rows.append(document(key, {"cents": cents}))
        return "listing", "patch", rows


def sample(samples, api, label, action, *args):
    offset = len(api.calls)
    start = perf_counter()
    result = action(*args)
    ms = (perf_counter() - start) * 1000
    calls = api.calls[offset:]
    samples.setdefault(label, []).append(
        (ms, len(calls), sum(a for a, _ in calls), sum(b for _, b in calls))
    )
    return result


def summary(samples):
    result = {}
    for label, values in samples.items():
        durations = sorted(row[0] for row in values)
        result[label] = {
            "n": len(values),
            "median_ms": round(median(durations), 3),
            "sum_ms": round(sum(durations), 3),
            "p95_ms": round(durations[math.ceil(0.95 * len(values)) - 1], 3),
            "http_calls": sorted({row[1] for row in values}),
            "median_request_body_bytes": median(row[2] for row in values),
            "median_response_body_bytes": median(row[3] for row in values),
        }
    return result


def canonical(rows):
    return sorted(rows, key=lambda row: row["sku"])


def check_native(rows, facets, native):
    if Counter(row["department"] for row in rows) != facets:
        raise ValueError("Facet mismatch")
    if native is not None:
        terms = native["terms"]["department"]
        native_counts = Counter(
            {bucket["value"]: bucket["count"] for bucket in terms["buckets"]}
        )
        if native_counts != facets:
            raise ValueError(
                f"Native facet differs from returned lexical population: {native_counts} != {facets}"
            )


def verify_update(layout, baseline, label):
    if label == "branch_stock":
        expected = [row for row in baseline[BRANCH] if row["sku"] != TARGET]
        actual, counts, buckets = layout.search(BRANCH, TERM)
        check_native(actual, counts, buckets)
        other, counts, buckets = layout.search("lake", TERM)
        check_native(other, counts, buckets)
        if canonical(actual) != expected or canonical(other) != baseline["lake"]:
            raise ValueError(
                "Stock update crossed a branch boundary or was not visible"
            )
    elif label == "national_copy":
        for store, expected in baseline.items():
            actual, counts, buckets = layout.search(store, MARKER)
            check_native(actual, counts, buckets)
            want = [
                {**row, "description": row["description"] + f" {MARKER}"}
                for row in expected
                if row["family"] == FAMILY
            ]
            if not want or canonical(actual) != want:
                raise ValueError(f"National copy update mismatched {store}")
    else:
        for store, expected in baseline.items():
            actual, counts, buckets = layout.search(store, TERM)
            check_native(actual, counts, buckets)
            affected = (
                UNOVERRIDDEN if label == "national_price_all_branches" else TARGET
            )
            applies = label == "national_price_all_branches" or store == "hill"
            want = [
                {**row, "cents": row["cents"] + 37}
                if applies and row["sku"] == affected
                else row
                for row in expected
            ]
            if canonical(actual) != want:
                raise ValueError(f"Price update or zone override mismatched {store}")


def mixed_run(layout, baseline, writes):
    """Run one search client concurrently with one durable writer."""
    reader = copy(layout)
    reader.api = copy(layout.api)
    reader.api.calls = []
    start = Barrier(2, timeout=5)
    writer_done = Event()
    prices_seen = Counter()
    failures = {"reader": [], "writer": [], "final_check": []}
    read_samples, write_samples = {}, {}
    read_windows, write_windows = [], []
    base_price = layout.catalog[UNOVERRIDDEN]["attributes"]["base_cents"]
    new_price = base_price + 37
    final_price = new_price if writes % 2 else base_price
    updates = {
        price: layout.price(UNOVERRIDDEN, price) for price in (base_price, new_price)
    }

    def expected(price, branch):
        return [
            {**row, "cents": price} if row["sku"] == UNOVERRIDDEN else row
            for row in baseline[branch]
        ]

    if any(expected(new_price, branch) == rows for branch, rows in baseline.items()):
        raise ValueError("Mixed-price SKU must appear in the search at every branch")

    def read():
        try:
            start.wait()
            while not writer_done.is_set():
                began = perf_counter()
                rows, facets, native = sample(
                    read_samples,
                    reader.api,
                    "search_plus_department_facet",
                    reader.search,
                    BRANCH,
                    TERM,
                )
                read_windows.append((began, perf_counter()))
                check_native(rows, facets, native)
                price = next(
                    (row["cents"] for row in rows if row["sku"] == UNOVERRIDDEN), None
                )
                if price not in updates or canonical(rows) != expected(price, BRANCH):
                    raise ValueError(
                        "Mixed search differs from both valid price versions"
                    )
                prices_seen[price] += 1
        except (OSError, RuntimeError, ValueError, LookupError) as error:
            failures["reader"].append(str(error))

    writes_attempted = 0

    def write():
        nonlocal writes_attempted
        try:
            start.wait()
            for index in range(writes):
                price = base_price if index % 2 else new_price
                writes_attempted += 1
                began = perf_counter()
                sample(
                    write_samples,
                    layout.api,
                    "price_durable_ack",
                    layout.api.write,
                    *updates[price],
                )
                write_windows.append((began, perf_counter()))
        except (OSError, RuntimeError, ValueError, LookupError) as error:
            failures["writer"].append(str(error))
        finally:
            writer_done.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        read_task = executor.submit(read)
        write_task = executor.submit(write)
        write_task.result()
        read_task.result()

    overlap = 0
    next_write = 0
    for read_start, read_end in read_windows:
        while (
            next_write < len(write_windows)
            and write_windows[next_write][1] <= read_start
        ):
            next_write += 1
        if next_write < len(write_windows) and write_windows[next_write][0] < read_end:
            overlap += 1
    if not overlap:
        failures["reader"].append(
            "No completed search overlapped a completed durable write"
        )

    final_prices = {}
    for branch in baseline:
        try:
            rows, facets, native = reader.search(branch, TERM)
            check_native(rows, facets, native)
            if canonical(rows) != expected(final_price, branch):
                raise ValueError(f"Final mixed price or search mismatch at {branch}")
            final_prices[branch] = final_price
        except (OSError, RuntimeError, ValueError, LookupError) as error:
            failures["final_check"].append(str(error))

    elapsed = write_windows[-1][1] - write_windows[0][0] if write_windows else None
    return {
        "measurements": {**summary(read_samples), **summary(write_samples)},
        "writes_attempted": writes_attempted,
        "writes_acknowledged": len(write_windows),
        "writes_per_second": round(len(write_windows) / elapsed, 2)
        if elapsed
        else None,
        "overlapping_searches": overlap,
        "prices_seen_at_elm_cents": dict(prices_seen),
        "final_prices_cents": final_prices,
        "physical_documents_per_write": len(updates[new_price][2]),
        "failures": failures,
    }


def run(args):
    market = Market(args.snapshot)
    run_id = "market-layout-" + uuid4().hex[:12]
    kinds = ("normalized", "sku", "listing")
    layouts = [
        Layout(Http(args.engine, args.route, f"{run_id}-{kind}"), kind, market)
        for kind in kinds
    ]
    health = layouts[0].api.call(method="GET")
    report = {
        "health": health,
        "prefix": run_id,
        "route": args.route,
        "seed": market.manifest["seed"],
        "fixture": market.manifest["tables"],
        "client_platform": platform.platform(),
        "layouts": {},
    }
    samples = {kind: {} for kind in kinds}
    for layout in layouts:
        api = layout.api
        tables = layout.initial()
        start = perf_counter()
        for name, rows in tables.items():
            api.create(name, rows)
            api.write(name, "upsert", rows)
        load_ms = (perf_counter() - start) * 1000
        report["layouts"][layout.kind] = {
            "load_ms": round(load_ms, 3),
            "stats_after_load": {
                name: select(
                    api.call(name, ":stats", method="GET"),
                    ("readiness", "live_segment_count", "indexed_seq", "committed_seq"),
                )
                for name in tables
            },
            "documents_by_namespace": {
                name: len(rows) for name, rows in tables.items()
            },
            "physical_mutation_documents": {},
        }

    source = {
        (row["store"], row["sku"]): select(row, (*COMMON, "available", "cents"))
        for row in market.listings()
    }
    all_stocked = {
        branch: canonical(
            row
            for (store, _), row in source.items()
            if store == branch
            and row["available"]
            and TERM in re.findall(r"\w+", catalog_text(row).lower())
        )
        for branch in (BRANCH, "lake", "hill")
    }
    baseline = {}
    for branch in (BRANCH, "lake", "hill"):
        for layout in layouts:
            rows, facets, native = layout.search(branch, TERM)
            check_native(rows, facets, native)
            if canonical(rows) != all_stocked[branch]:
                raise ValueError(f"Market snapshot search mismatch at {branch}")
            baseline[branch] = canonical(rows)
            if not rows:
                raise ValueError("Steady-state lexical query was empty")
    report["baseline_matches"] = {
        branch: len(rows) for branch, rows in baseline.items()
    }
    report["baseline_department_facets"] = {
        branch: dict(Counter(row["department"] for row in rows))
        for branch, rows in baseline.items()
    }
    if args.mixed:
        report["workload"] = {
            "mode": "mixed",
            "reader_clients": 1,
            "writer_clients": 1,
            "writes_per_layout": args.iterations,
            "branch": BRANCH,
            "query": TERM,
            "updated_sku": UNOVERRIDDEN,
        }
        for layout in layouts:
            evidence = report["layouts"][layout.kind]
            del evidence["physical_mutation_documents"]
            evidence["mixed"] = mixed_run(layout, baseline, args.iterations)
        return report
    original = source[BRANCH, TARGET]["available"]
    market.advance()
    updated = next(
        row["available"]
        for row in market.listings()
        if row["store"] == BRANCH and row["sku"] == TARGET
    )
    if original != 1 or updated != 0:
        raise ValueError(
            "Fixture no longer exercises reservation of the last sellable pack"
        )
    for repeat in range(args.iterations):
        for index in range(len(layouts)):
            layout = layouts[(index + repeat) % len(layouts)]
            api, metrics = layout.api, samples[layout.kind]
            branch = (BRANCH, "lake", "hill")[repeat % 3]
            rows, facets, native = sample(
                metrics,
                api,
                "search_plus_department_facet",
                layout.search,
                branch,
                TERM,
            )
            check_native(rows, facets, native)
            if canonical(rows) != baseline[branch]:
                raise ValueError("Warm search differs from the validated baseline")

    for repeat in range(args.iterations):
        for index in range(len(layouts)):
            layout = layouts[(index + repeat) % len(layouts)]
            api, metrics = layout.api, samples[layout.kind]
            prices = {
                sku: layout.catalog[sku]["attributes"]["base_cents"]
                for sku in (TARGET, UNOVERRIDDEN)
            }
            for label, update, restore in (
                ("branch_stock", layout.stock(updated), layout.stock(original)),
                ("national_copy", layout.copy(True), layout.copy(False)),
                (
                    "national_price_with_override",
                    layout.price(TARGET, prices[TARGET] + 37),
                    layout.price(TARGET, prices[TARGET]),
                ),
                (
                    "national_price_all_branches",
                    layout.price(UNOVERRIDDEN, prices[UNOVERRIDDEN] + 37),
                    layout.price(UNOVERRIDDEN, prices[UNOVERRIDDEN]),
                ),
            ):
                name, operation, docs = update
                report["layouts"][layout.kind]["physical_mutation_documents"][label] = (
                    len(docs)
                )
                sample(
                    metrics,
                    api,
                    label + "_durable_ack",
                    api.write,
                    name,
                    operation,
                    docs,
                )

                sample(
                    metrics,
                    api,
                    label + "_visibility_check",
                    verify_update,
                    layout,
                    baseline,
                    label,
                )
                api.write(*restore)
    for layout in layouts:
        for store, expected in baseline.items():
            rows, facets, native = layout.search(store, TERM)
            check_native(rows, facets, native)
            marker_rows, marker_facets, marker_native = layout.search(store, MARKER)
            check_native(marker_rows, marker_facets, marker_native)
            if canonical(rows) != expected or marker_rows:
                raise ValueError(f"Final restoration failed in {layout.kind}/{store}")
    for kind, values in samples.items():
        report["layouts"][kind]["measurements"] = summary(values)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--engine", required=True)
    parser.add_argument("--route", choices=("direct", "by-name"), default="direct")
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument(
        "--mixed",
        action="store_true",
        help="run one concurrent search client and price writer per layout instead of serial timings",
    )
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("--iterations must be positive")
    report = run(args)
    print(json.dumps(report, indent=2))
    if args.mixed and any(
        any(layout["mixed"]["failures"].values())
        for layout in report["layouts"].values()
    ):
        sys.exit(1)
