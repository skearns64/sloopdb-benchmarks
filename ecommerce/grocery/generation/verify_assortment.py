"""Reconcile all shelf rows, opening balances and effective prices."""

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path

from assortment import AS_OF, STORE_COUNTS, catalog
from products import sha


def read(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(source, root):
    manifest = json.loads((root / "manifest.json").read_text())
    require(
        sha(source / "manifest.json") == manifest["source_manifest_sha256"],
        "Wrong item master",
    )
    items = catalog(source)
    for name, details in manifest["files"].items():
        require(sha(root / name) == details["sha256"], f"Checksum mismatch in {name}")

    def check_rows(name, observed):
        require(
            observed == manifest["files"][name]["rows"], f"Row count mismatch in {name}"
        )

    nodes = {row["id"]: row for row in read(root / "nodes.csv.gz")}
    check_rows("nodes.csv.gz", len(nodes))
    stores = {key: row for key, row in nodes.items() if row["kind"] == "store"}
    dc_ids = {key for key, row in nodes.items() if row["kind"] == "dc"}
    zones = {row["zone"] for row in stores.values()}
    require(len(stores) == manifest["stores"], "Wrong store count")
    require(len(dc_ids) == manifest["distribution_centers"], "Wrong DC count")
    require(len(zones) == manifest["price_zones"], "Wrong price zone count")
    require(
        all(
            len({row["market"] for row in stores.values() if row["zone"] == zone}) == 1
            for zone in zones
        ),
        "Price zone crosses markets",
    )

    prices = {}
    local_overrides = {branch: set() for branch in stores}
    scopes = Counter()
    for row in read(root / "price_book.csv.gz"):
        sku, scope, key = row["sku_id"], row["scope"], row["scope_key"]
        identity = (sku, scope, key)
        require(
            sku in items
            and identity not in prices
            and row["currency"] == "USD"
            and row["channel"] == "all"
            and int(row["cents"]) > 0
            and row["per_stock_q"] == "1"
            and row["starts"] <= AS_OF
            and not row["ends"],
            f"Invalid price {identity}",
        )
        if scope == "node":
            local_overrides[key].add(sku)
        else:
            require(
                (scope == "zone" and key in zones) or (scope == "chain" and key == "*"),
                f"Unknown price scope {identity}",
            )
        prices[identity] = int(row["cents"])
        scopes[scope] += 1
    check_rows("price_book.csv.gz", len(prices))
    require(scopes["chain"] == len(items), "Incomplete chain price book")

    lots = {}
    for dc in sorted(dc_ids):
        name = f"lots/{dc}.csv.gz"
        found = set()
        for row in read(root / name):
            sku = row["sku_id"]
            require(
                sku not in found
                and row["source_fdc_id"] == items[sku][0]
                and row["supplying_dc"] == dc
                and row["lot_id"] == f"{dc}-{sku}",
                f"Invalid lot {row['lot_id']}",
            )
            found.add(sku)
        check_rows(name, len(found))
        lots[dc] = found

    answers = json.loads((root / "answer_key.json").read_text())
    expected = {(row["node_id"], row["sku_id"]): row for row in answers}
    require(len(expected) == len(answers), "Repeated answer key")
    check_rows("answer_key.json", len(expected))
    checked = set()
    all_skus = set()
    pairs = stockouts = 0
    assortment_origins = Counter()
    stocking_by_dc = {dc: set() for dc in dc_ids}
    for branch, node in sorted(stores.items()):
        assortment = f"assortment/{branch}.csv.gz"
        inventory = f"opening_inventory/{branch}.csv.gz"
        branch_skus = set()
        dc = node["supply_node"]
        branch_stockouts = 0
        for listing, stock in zip(
            read(root / assortment), read(root / inventory), strict=True
        ):
            sku = listing["sku_id"]
            on_hand, blocked, safety = (
                int(stock[key]) for key in ("on_hand_q", "blocked_q", "safety_q")
            )
            if not (
                listing["node_id"] == stock["node_id"] == branch
                and sku == stock["sku_id"]
                and sku not in branch_skus
                and sku in lots[dc]
                and stock["lot_id"] == f"{dc}-{sku}"
                and min(blocked, safety) >= 0
                and on_hand >= blocked + safety
                and stock["observed_at"] == AS_OF
                and listing["sale_modes"] == node["sale_modes"]
                and listing["starts"] <= AS_OF
                and not listing["ends"]
            ):
                raise ValueError(f"Unreconciled assortment or stock for {branch}/{sku}")
            branch_skus.add(sku)
            sellable = on_hand - blocked - safety
            branch_stockouts += not sellable
            assortment_origins[listing["range_origin"]] += 1
            key = (branch, sku)
            if key in expected:
                chain = prices[sku, "chain", "*"]
                zone = prices.get((sku, "zone", node["zone"]))
                local = prices.get((sku, "node", branch))
                actual = {
                    "node_id": branch,
                    "sku_id": sku,
                    "zone": node["zone"],
                    "sellable_q": sellable,
                    "chain_cents": chain,
                    "zone_cents": zone,
                    "node_cents": local,
                    "effective_cents": local or zone or chain,
                }
                require(actual == expected[key], f"Answer mismatch for {key}")
                checked.add(key)
        count = len(branch_skus)
        check_rows(assortment, count)
        check_rows(inventory, count)
        target = manifest["stores_detail"][branch]
        require(
            count == STORE_COUNTS[node["format"]] == target["ranged_skus"],
            f"Wrong assortment size for {branch}",
        )
        require(
            branch_stockouts == target["stockouts"],
            f"Wrong stockout count for {branch}",
        )
        require(
            local_overrides[branch] <= branch_skus, f"Unranged local price at {branch}"
        )
        all_skus.update(branch_skus)
        stocking_by_dc[dc].update(branch_skus)
        pairs += count
        stockouts += branch_stockouts
    require(stocking_by_dc == lots, "Unassigned DC lot")
    require(checked == expected.keys(), "Missing answer key records")
    require(pairs == manifest["ranged_store_sku_pairs"], "Wrong total assortment")
    require(stockouts == manifest["stockouts"], "Wrong total stockout count")
    require(len(all_skus) == manifest["ranged_skus"], "Wrong range coverage")
    return {
        "nodes": len(nodes),
        "distinct_ranged_skus": len(all_skus),
        "pairs": pairs,
        "stockouts": stockouts,
        "prices": dict(scopes),
        "lots": sum(map(len, lots.values())),
        "exact_answers": len(checked),
        "range_origins": dict(assortment_origins),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("release", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.source, args.release), indent=2))
