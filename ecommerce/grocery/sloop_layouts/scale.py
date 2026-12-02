"""Load one USDA retailer release into three fresh public SloopDB layouts."""

import argparse
import csv
import hashlib
import json
import platform
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path
from threading import Barrier, Event
from time import perf_counter, sleep
from uuid import uuid4

from compare import Http, document, eq, sample, summary

STORES = 6
SHARDS = 128
PAGE = 200
KEYS = 96
TOP = 20
FACET_LIMIT = 300
KINDS = ("normalized", "sku", "listing")
CATALOG = ("sku", "family", "gtin14", "fdc_id", "title", "department", "shard")
STATE = ("sku", "store", "available")
TOKEN = re.compile("[a-z0-9]+")


def chunks(rows, size):
    rows = iter(rows)
    while batch := list(islice(rows, size)):
        yield batch


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def derive(master, label, description="", shards=SHARDS):
    sku = master["retailer_item"]
    value = int.from_bytes(hashlib.sha256(f"42:{sku}".encode()).digest()[:8], "big")
    home = value % STORES
    secondary = (home + 1 + (value // STORES) % (STORES - 1)) % STORES
    stores = (home, secondary) if (value // 30) % 2 else (home,)
    family = master.get("family_id") or sku
    catalog = {
        "sku": sku,
        "family": family,
        "gtin14": master["gtin14"],
        "fdc_id": master["source_fdc_id"],
        "title": master["display_name"],
        "department": label["branded_food_category"] or "Unclassified",
        "shard": (value // 60) % shards,
    }
    price = 129 + (value // 3840) % 1472
    stock = {str(store): (value // 5652480 + store * 17) % 71 for store in stores}
    text = f"{catalog['title']} {description}"
    return catalog, " ".join(TOKEN.findall(text.lower())), price, stock


def editorial_manifest(source, descriptions):
    if descriptions is None:
        return None
    manifest = json.loads((descriptions / "manifest.json").read_text())
    if manifest["source_manifest_sha256"] != checksum(source / "manifest.json"):
        raise ValueError("Editorial release belongs to a different catalog")
    path = descriptions / manifest["description_file"]
    if checksum(path) != manifest["sha256"]:
        raise ValueError(f"Editorial checksum mismatch: {path}")
    return manifest


def editorial_rows(root, manifest, masters):
    if root is None:
        return {}
    expected = {
        row["source_fdc_id"]: (row["retailer_item"], row["gtin14"]) for row in masters
    }
    found = {}
    with (root / manifest["description_file"]).open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            fdc_id = row["fdc_id"]
            if fdc_id not in expected:
                continue
            if (
                fdc_id in found
                or expected[fdc_id] != (row["retailer_item"], row["gtin14"])
                or not row["description"].strip()
            ):
                raise ValueError(
                    f"Invalid editorial identity or description for {fdc_id}"
                )
            found[fdc_id] = row["description"]
    if found.keys() != expected.keys():
        raise ValueError("Editorial release does not cover the selected catalog")
    return found


def source(root, count, descriptions=None, editorial=None):
    manifest = json.loads((root / "manifest.json").read_text())
    paths = (root / "retail_item_master.csv", root / "supplier_labels.jsonl")
    for path in paths:
        if checksum(path) != manifest["files"][path.name]["sha256"]:
            raise ValueError(f"Release checksum mismatch: {path}")
    with paths[0].open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        masters = list(islice(reader, count))
    if len(masters) != count:
        raise ValueError("Requested more SKUs than the source release supplies")
    ids = {row["source_fdc_id"] for row in masters}
    labels = {}
    with paths[1].open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            if row["fdc_id"] in ids:
                labels[row["fdc_id"]] = row
    if len(ids) != count or ids != labels.keys():
        raise ValueError("USDA master/label identity mismatch")
    copy = editorial_rows(descriptions, editorial, masters)
    # Preserve the shard field on the original title-only 120k evidence.
    shards = 64 if count <= 120000 and editorial is None else SHARDS
    records = [
        derive(
            row,
            labels[row["source_fdc_id"]],
            copy.get(row["source_fdc_id"], ""),
            shards,
        )
        for row in masters
    ]
    if len({row[0]["family"] for row in records}) != count:
        raise ValueError(
            "This release path requires a 1:1 family mapping. Define family-level text and variant expansion for a many-SKU family release."
        )
    return (
        manifest,
        records,
        "declared family_id or SKU fallback"
        if "family_id" in masters[0]
        else "one family per observed SKU; source has no declared family IDs",
    )


def rows(records, name, kind):
    for catalog, text, price, stock in records:
        sku, family = catalog["sku"], catalog["family"]
        if name == "family":
            yield document(family, catalog, text)
        elif name == "sku":
            if kind == "normalized":
                yield document(sku, {"sku": sku, "family": family, "cents": price})
            else:
                yield document(sku, {**catalog, "cents": price}, text)
        else:
            for store, available in stock.items():
                attrs = {"sku": sku, "store": store, "available": available}
                doc_id = f"{store}-{sku}"
                if name == "state":
                    yield document(doc_id, attrs)
                else:
                    yield document(doc_id, {**catalog, **attrs, "cents": price}, text)


def gt(field, value):
    return {"gt": {"field": field, "value": value}}


def in_keys(field, keys):
    return {"in": {"field": field, "values": keys}}


def query(api, name, fields, predicates, term="", limit=PAGE, facets=False):
    body = {
        "limit": limit,
        "projection": {"fields": list(fields)},
        "filters": {"all": list(predicates)},
        "rank": {"mode": "text", "query": term} if term else {"mode": "match_all"},
    }
    if term:
        body["filters"]["all"].append(
            {"text": {"fields": ["text"], "query": term, "operator": "or"}}
        )
    if facets:
        body["aggregations"] = {
            "terms": [{"field": "department", "limit": FACET_LIMIT}]
        }
    result = api.call(name, ":query", body)
    hits = result["hits"]
    if facets:
        buckets = result["aggregations"]["terms"]["department"]["buckets"]
        if len(buckets) >= FACET_LIMIT:
            raise ValueError("Department facet reached its public request cap")
        return hits, Counter({row["value"]: row["count"] for row in buckets})
    return hits


def exhaustive(api, name, fields, predicates, term, low=0, high=SHARDS):
    predicates_in_range = (
        *predicates,
        {"gte": {"field": "shard", "value": low}},
        {"lt": {"field": "shard", "value": high}},
    )
    hits = query(api, name, fields, predicates_in_range, term)
    if len(hits) < PAGE:
        return hits
    if high - low == 1:
        raise ValueError(
            f"Shard {low} reached the {PAGE}-hit cap in {name}; increase SHARDS"
        )
    middle = (low + high) // 2
    return exhaustive(api, name, fields, predicates, term, low, middle) + exhaustive(
        api, name, fields, predicates, term, middle, high
    )


def search(api, kind, store, term, category=None, verify_all=False):
    local = (eq("store", store), gt("available", 0))
    filters = (eq("department", category),) if category else ()
    if kind == "listing":
        hits, facets = query(
            api,
            "listing",
            (*CATALOG, "available", "cents"),
            (*local, *filters),
            term,
            limit=TOP,
            facets=True,
        )
        if verify_all:
            complete = exhaustive(
                api,
                "listing",
                (*CATALOG, "available", "cents"),
                (*local, *filters),
                term,
            )
            return [hit["fields"] for hit in complete], facets
        return [hit["fields"] for hit in hits], facets

    namespace = "family" if kind == "normalized" else "sku"
    fields = CATALOG if kind == "normalized" else (*CATALOG, "cents")
    ranked = exhaustive(api, namespace, fields, filters, term)
    scores = {hit["fields"]["sku"]: hit["meta"]["score"] for hit in ranked}
    output = []
    for batch in chunks((hit["fields"] for hit in ranked), KEYS):
        ids = [r["sku"] for r in batch]
        store_hits = query(api, "state", STATE, (*local, in_keys("sku", ids)))
        inventory = {
            hit["fields"]["sku"]: hit["fields"]["available"] for hit in store_hits
        }
        if kind == "normalized" and inventory:
            sku_hits = query(
                api, "sku", ("sku", "cents"), (in_keys("sku", list(inventory)),)
            )
            prices = {hit["fields"]["sku"]: hit["fields"]["cents"] for hit in sku_hits}
        else:
            prices = (
                {row["sku"]: row["cents"] for row in batch} if kind == "sku" else {}
            )
        output.extend(
            {**row, "cents": prices[row["sku"]], "available": inventory[row["sku"]]}
            for row in batch
            if row["sku"] in inventory
        )
    output.sort(key=lambda row: (-scores[row["sku"]], row["sku"]))
    return output if verify_all else output[:TOP], Counter(
        row["department"] for row in output
    )


def verify(rows, facet, expected, *, full=False, hot=None, allow_variant=False):
    if facet != Counter(row["department"] for row in expected.values()):
        raise ValueError(
            f"Facet mismatch: {sum(facet.values())} live vs {len(expected)} expected"
        )
    actual = {row["sku"]: row for row in rows}
    wanted_size = len(expected) if full else min(TOP, len(expected))
    if (
        len(rows) != wanted_size
        or len(actual) != len(rows)
        or actual.keys() - expected.keys()
    ):
        raise ValueError(
            f"Unexpected membership or truncated page: got {len(rows)}, wanted {wanted_size}"
        )
    for sku, row in actual.items():
        want = expected[sku]
        if (
            sku == hot
            and allow_variant
            and row["available"] in (want["available"], want["available"] + 1)
            and row["cents"] in (want["cents"], want["cents"] + 37)
        ):
            want = {**want, "available": row["available"], "cents": row["cents"]}
        if row != want:
            raise ValueError(f"Projected facts differ for {sku}: {row} vs {want}")


def mutate(api, kind, hot, store, stock, price):
    sku = hot["sku"]
    state = document(f"{store}-{sku}", {"available": stock})
    if kind == "listing":
        docs = [
            document(f"{branch}-{sku}", {"cents": price}) for branch in hot["stores"]
        ]
        next(doc for doc in docs if doc["id"] == state["id"])["attributes"][
            "available"
        ] = stock
        api.write("listing", "patch", docs)
    else:
        api.write("state", "patch", [state])
        api.write("sku", "patch", [document(sku, {"cents": price})])


def new_client(args, prefix):
    return Http(args.engine, args.route, prefix)


def mixed(args, prefix, kind, expected, hot, deadline):
    reader = new_client(args, prefix)
    writer = new_client(args, prefix)
    gate = Barrier(2, timeout=5)
    done = Event()
    windows = {}
    reads, writes = {}, {}

    def read():
        gate.wait()
        while not done.is_set():
            check_deadline(deadline)
            result = sample(
                reads,
                reader,
                "rank_plus_stock_keyword_facets",
                search,
                reader,
                kind,
                args.store,
                args.term,
                args.category,
            )
            verify(*result, expected, hot=hot["sku"], allow_variant=True)

    def write():
        gate.wait()
        start = perf_counter()
        try:
            for i in range(args.updates):
                check_deadline(deadline)
                price = hot["cents"] + (37 if i % 2 == 0 else 0)
                stock = hot["available"] + (1 if i % 2 == 0 else 0)
                sample(
                    writes,
                    writer,
                    "stock_and_price_ack",
                    mutate,
                    writer,
                    kind,
                    hot,
                    args.store,
                    stock,
                    price,
                )
        finally:
            windows["writer_seconds"] = perf_counter() - start
            done.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        read_task, write_task = executor.submit(read), executor.submit(write)
        write_task.result()
        read_task.result()
    if not reads:
        raise ValueError("No searches completed during the writer interval")
    final_delta = args.updates % 2
    final = search(reader, kind, args.store, args.term, args.category, verify_all=True)
    want = {
        **expected,
        hot["sku"]: {
            **expected[hot["sku"]],
            "cents": hot["cents"] + final_delta * 37,
            "available": hot["available"] + final_delta,
        },
    }
    verify(*final, want, full=True)
    return {
        **windows,
        "logical_updates_per_second": round(
            args.updates / windows["writer_seconds"], 2
        ),
        "successful_logical_updates": args.updates,
        "errors": 0,
        "measurements": {**summary(reads), **summary(writes)},
    }


def check_deadline(deadline):
    if perf_counter() >= deadline:
        raise TimeoutError(
            "Retailer-scale run reached its configured wall-clock budget"
        )


def optimize(api, names, deadline):
    started = perf_counter()
    for name in names:
        api.call(name, ":optimize", {"target_segments": 1})
    pending, ready = set(names), {}
    while pending:
        check_deadline(deadline)
        for name in sorted(pending):
            stats = api.call(name, ":stats", method="GET")
            if (
                stats["live_segment_count"] == 1
                and stats["indexed_seq"] == stats["committed_seq"]
                and stats["readiness"]["index_ready"]
                and stats["readiness"]["optimized"]
            ):
                pending.remove(name)
                ready[name] = {
                    key: stats[key]
                    for key in (
                        "live_segment_count",
                        "indexed_seq",
                        "committed_seq",
                        "readiness",
                    )
                }
        if pending:
            sleep(0.5)
    return round(perf_counter() - started, 3), ready


def run(args, report):
    deadline = perf_counter() + args.deadline_seconds
    editorial = editorial_manifest(args.release, args.descriptions)
    manifest, records, family_policy = source(
        args.release, args.skus, args.descriptions, editorial
    )
    report.update(
        {
            "release": manifest,
            "editorial": editorial,
            "family_policy": family_policy,
            "skus": len(records),
        }
    )
    assortments = Counter(store for _, _, _, stock in records for store in stock)
    report["assortment_rows_by_store"] = dict(sorted(assortments.items()))
    expected = {
        fields["sku"]: {**fields, "available": stock[args.store], "cents": price}
        for fields, text, price, stock in records
        if stock.get(args.store, 0) > 0
        and args.term in text.split()
        and (not args.category or fields["department"] == args.category)
    }
    if len(expected) < TOP:
        raise ValueError(f"Choose a term/store with at least {TOP} stocked source hits")
    report["expected_matches"] = len(expected)
    report["expected_department_facet"] = dict(
        Counter(r["department"] for r in expected.values())
    )
    hot = min(expected.values(), key=lambda row: row["sku"])
    hot = {
        **hot,
        "stores": next(
            list(stock) for r, _, _, stock in records if r["sku"] == hot["sku"]
        ),
    }
    report["hot_sku"] = hot["sku"]
    for kind in KINDS:
        prefix = f"{report['prefix']}-{kind}"
        api = new_client(args, prefix)
        report["health"] = api.call(method="GET")
        names = {
            "normalized": ("family", "sku", "state"),
            "sku": ("sku", "state"),
            "listing": ("listing",),
        }[kind]
        evidence = {"durably_loaded_documents": {}, "stats_after_load": {}}
        report["layouts"][kind] = evidence
        start = perf_counter()
        for name in names:
            count = 0
            for batch in chunks(rows(records, name, kind), args.batch):
                check_deadline(deadline)
                if not count:
                    api.create(name, batch)
                api.call(
                    name, ":writeDocuments", {"upsert": batch, "durability": "durable"}
                )
                count += len(batch)
                evidence["durably_loaded_documents"][name] = count
            print(
                f"{kind}/{name}: {count} durable documents", file=sys.stderr, flush=True
            )
            stats = api.call(name, ":stats", method="GET")
            evidence["stats_after_load"][name] = {
                field: stats[field]
                for field in (
                    "live_segment_count",
                    "indexed_seq",
                    "committed_seq",
                    "readiness",
                )
            }
        evidence["load_seconds"] = round(perf_counter() - start, 3)
        if args.optimize:
            seconds, ready = optimize(api, names, min(deadline, perf_counter() + 120))
            evidence["optimize_seconds"] = seconds
            evidence["stats_before_search"] = ready
        verify(
            *search(api, kind, args.store, args.term, args.category, verify_all=True),
            expected,
            full=True,
        )
        for _ in range(args.warmups):
            check_deadline(deadline)
            verify(*search(api, kind, args.store, args.term, args.category), expected)
        results = {}
        for _ in range(args.reads):
            check_deadline(deadline)
            output = sample(
                results,
                api,
                "rank_plus_stock_keyword_facets",
                search,
                api,
                kind,
                args.store,
                args.term,
                args.category,
            )
            verify(*output, expected)
        evidence["steady"] = summary(results)
        if args.updates:
            evidence["mixed"] = mixed(args, prefix, kind, expected, hot, deadline)
        print(
            f"{kind}: query correctness checks passed",
            file=sys.stderr,
            flush=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("--engine", required=True)
    parser.add_argument("--route", choices=("direct", "by-name"), default="direct")
    parser.add_argument("--skus", type=int, default=120000)
    parser.add_argument("--batch", type=int, default=500)
    parser.add_argument(
        "--descriptions", type=Path, help="verified editorial release directory"
    )
    parser.add_argument(
        "--optimize",
        action="store_true",
        help="require one optimized segment per namespace before timing",
    )
    parser.add_argument("--warmups", type=int, default=0)
    parser.add_argument("--store", choices=tuple(map(str, range(STORES))), default="0")
    parser.add_argument("--term", default="cheese")
    parser.add_argument("--category", help="optional exact USDA category filter")
    parser.add_argument("--reads", type=int, default=8)
    parser.add_argument("--updates", type=int, default=15)
    parser.add_argument("--deadline-seconds", type=int, default=600)
    args = parser.parse_args()
    if not (
        args.skus >= 1
        and 1 <= args.batch <= 1000
        and args.reads > 0
        and args.updates >= 0
        and args.warmups >= 0
        and args.deadline_seconds > 0
        and TOKEN.fullmatch(args.term)
    ):
        parser.error("invalid corpus size, batch, timing counts, deadline or token")
    report = {
        "prefix": "market-scale-" + uuid4().hex[:10],
        "command": [Path(sys.argv[0]).name, *sys.argv[1:]],
        "warmup_reads": args.warmups,
        "route": args.route,
        "client_platform": platform.platform(),
        "term": args.term,
        "store": args.store,
        "category_filter": args.category,
        "batch_size": args.batch,
        "reader_clients": 1,
        "writer_clients_during_mixed": 1,
        "layouts": {},
    }
    try:
        run(args, report)
    except (OSError, RuntimeError, ValueError, LookupError) as error:
        report["failure"] = str(error)
    print(json.dumps(report, indent=2))
    if "failure" in report:
        sys.exit(1)


if __name__ == "__main__":
    main()
