"""Build a dated buying, opening inventory and price release from a USDA item master."""

import argparse
import csv
import gzip
import io
import json
import math
import random
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from products import sha

AS_OF = "2025-06-11T21:00:00Z"
STARTS = "2025-06-01T00:00:00Z"
# Hub coordinates describe eight fictional markets. Stores are offset from each hub.
MARKETS = (
    ("Washington", "America/Los_Angeles", 47.61, -122.33),
    ("Oregon", "America/Los_Angeles", 45.52, -122.68),
    ("California", "America/Los_Angeles", 38.58, -121.49),
    ("Mountain", "America/Denver", 39.74, -104.99),
    ("Plains", "America/Chicago", 41.26, -95.94),
    ("Texas", "America/Chicago", 30.27, -97.74),
    ("Gulf", "America/Chicago", 30.45, -91.14),
    ("Midwest", "America/Chicago", 43.07, -89.40),
)
STORE_COUNTS = {"compact": 22_000, "supermarket": 30_000, "destination": 38_000}
FORMATS = ("compact", "supermarket", "supermarket", "supermarket", "destination")
HEADINGS = (
    "price_id,sku_id,scope,scope_key,channel,currency,cents,per_stock_q,starts,ends"
)


@contextmanager
def compressed_csv(path, header, counts):
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        path.open("wb") as raw,
        gzip.GzipFile(
            fileobj=raw, filename="", mode="wb", compresslevel=1, mtime=0
        ) as gz,
        io.TextIOWrapper(gz, encoding="utf-8", newline="") as stream,
    ):
        stream.write(header + "\n")
        count = 0

        def append(line):
            nonlocal count
            stream.write(line + "\n")
            count += 1

        yield append
    counts[path] = count


def catalog(source):
    """Join the two frozen source extracts before assigning any retailer facts."""
    manifest = json.loads((source / "manifest.json").read_text())
    for name in ("retail_item_master.csv", "supplier_labels.jsonl"):
        if sha(source / name) != manifest["files"][name]["sha256"]:
            raise ValueError(f"Source checksum mismatch for {name}")
    with (source / "retail_item_master.csv").open(
        newline="", encoding="utf-8"
    ) as stream:
        master = list(csv.DictReader(stream))
    with (source / "supplier_labels.jsonl").open(encoding="utf-8") as stream:
        labels = {
            str(row["fdc_id"]): row.get("branded_food_category") or "Unclassified"
            for row in map(json.loads, stream)
        }
    by_sku = {
        row["retailer_item"]: (row["source_fdc_id"], labels[row["source_fdc_id"]])
        for row in master
    }
    if len(by_sku) != len(master) or len(labels) != len(master):
        raise ValueError("Catalog identities are not unique and complete")
    return by_sku


def base_price(category, rng):
    category = category.lower()
    if any(
        term in category for term in ("seafood", "beef", "pork", "poultry", "spirits")
    ):
        typical = 999
    elif any(
        term in category for term in ("frozen", "meal", "dinners", "cheese", "oil")
    ):
        typical = 549
    elif any(
        term in category for term in ("water", "canned", "beans", "yogurt", "soup")
    ):
        typical = 249
    else:
        typical = 399
    raw = round(typical * math.exp(rng.gauss(0, 0.55)) / 10) * 10 + 9
    return min(max(raw, 49), 5999)


def store_location(index):
    market = index * len(MARKETS) // 400
    zone_count = 2 + (market % 2 == 0)
    zone_index = (market // 2) * 5 + (3 if market % 2 else 0)
    zone = f"Z{zone_index + 1 + (index % 50) * zone_count // 50:02d}"
    region, timezone, latitude, longitude = MARKETS[market]
    return market, zone, region, timezone, latitude, longitude


def opening_stock(rng, tier):
    # Fast sellers carry deeper stock, while the local tail runs thin more often.
    if rng.random() < (0.035, 0.055, 0.065, 0.105)[tier]:
        return 0, 0, 0
    available = 1 + min(160, int(rng.expovariate(1 / (29, 18, 13, 8)[tier])))
    blocked = int(rng.random() < 0.02)
    safety = int(tier < 2 and available >= 4) * (2 - tier)
    return available + blocked + safety, blocked, safety


def write_release(source, root, stores, seed):
    items = catalog(source)
    item_ids = sorted(items)
    if len(item_ids) != 120_000:
        raise ValueError("Expected the pinned 120,000-SKU master")
    rng = random.Random(seed)
    ranked = item_ids.copy()
    rng.shuffle(ranked)
    core = ranked[:12_000]
    pool = ranked[12_000:]
    regions = [rng.sample(pool, 7000) for _ in MARKETS]
    format_items = {fmt: rng.sample(pool, 2500) for fmt in STORE_COUNTS}
    prices = {sku: base_price(category, rng) for sku, (_, category) in items.items()}
    counts = {}
    lot_items = [set() for _ in MARKETS]
    listed_skus = set()
    store_counts, total_stockouts = {}, 0
    effective_examples = []

    with (
        compressed_csv(
            root / "nodes.csv.gz",
            "id,name,kind,format,market,zone,timezone,latitude,longitude,supply_node,sale_modes",
            counts,
        ) as node,
        compressed_csv(root / "price_book.csv.gz", HEADINGS, counts) as price,
    ):

        def write_price(sku, scope, key, cents):
            price(
                f"{scope}-{key}-{sku},{sku},{scope},{key},all,USD,{cents},1,{STARTS},"
            )

        for sku in item_ids:
            write_price(sku, "chain", "*", prices[sku])
        locations = [store_location(index) for index in range(stores)]
        zones = {loc[1] for loc in locations}
        zone_prices = {}
        for zone in sorted(zones):
            zone_rng = random.Random(f"{seed}:zone:{zone}")
            overrides = {
                sku: max(49, prices[sku] + zone_rng.choice((-30, -20, 20, 30, 50)))
                for sku in sorted(zone_rng.sample(item_ids, 2400))
            }
            zone_prices[zone] = overrides
            for sku, cents in overrides.items():
                write_price(sku, "zone", zone, cents)

        for market, (region, tz, lat, lon) in enumerate(MARKETS):
            if any(loc[0] == market for loc in locations):
                node(
                    f"DC{market + 1:02d},{region} distribution center,dc,,{region},,{tz},{lat},{lon},,"
                )
        for index, (market, zone, region, tz, lat, lon) in enumerate(locations):
            branch = f"{index + 1:03d}"
            fmt = FORMATS[index % len(FORMATS)]
            target = STORE_COUNTS[fmt]
            shop_rng = random.Random(f"{seed}:store:{branch}")
            dc = f"DC{market + 1:02d}"
            latitude = lat + shop_rng.uniform(-1.0, 1.0)
            longitude = lon + shop_rng.uniform(-1.0, 1.0)
            modes = (
                "in_store|pickup" if fmt == "compact" else "in_store|pickup|delivery"
            )
            node(
                f"{branch},Daybreak {region} {branch},store,{fmt},{region},{zone},{tz},{latitude:.5f},{longitude:.5f},{dc},{modes}"
            )
            tiers = dict.fromkeys(core, 0)
            for sku in regions[market]:
                tiers.setdefault(sku, 1)
            for sku in format_items[fmt]:
                tiers.setdefault(sku, 2)
            for sku in shop_rng.sample(
                [sku for sku in pool if sku not in tiers], target - len(tiers)
            ):
                tiers[sku] = 3
            listed_skus.update(tiers)
            lot_items[market].update(tiers)
            local_prices = {}
            for sku in sorted(shop_rng.sample(sorted(tiers), 30)):
                base = zone_prices[zone].get(sku, prices[sku])
                local_prices[sku] = max(49, base + shop_rng.choice((-20, 20, 30)))
                write_price(sku, "node", branch, local_prices[sku])
            stockouts = 0
            with (
                compressed_csv(
                    root / "assortment" / f"{branch}.csv.gz",
                    "node_id,sku_id,sale_modes,range_origin,starts,ends",
                    counts,
                ) as listing,
                compressed_csv(
                    root / "opening_inventory" / f"{branch}.csv.gz",
                    "node_id,sku_id,lot_id,on_hand_q,blocked_q,safety_q,observed_at",
                    counts,
                ) as stock,
            ):
                examples = {sku for sku in local_prices if sku in zone_prices[zone]}
                examples.update(list(local_prices)[:1])
                origins = ("national_core", "regional", "format", "local")
                for sku in sorted(tiers):
                    tier = tiers[sku]
                    on_hand, blocked, safety = opening_stock(shop_rng, tier)
                    listing(f"{branch},{sku},{modes},{origins[tier]},{STARTS},")
                    stock(
                        f"{branch},{sku},{dc}-{sku},{on_hand},{blocked},{safety},{AS_OF}"
                    )
                    stockouts += on_hand == 0
                    if sku in examples:
                        effective_examples.append(
                            {
                                "node_id": branch,
                                "sku_id": sku,
                                "zone": zone,
                                "sellable_q": on_hand - blocked - safety,
                                "chain_cents": prices[sku],
                                "zone_cents": zone_prices[zone].get(sku),
                                "node_cents": local_prices[sku],
                                "effective_cents": local_prices[sku],
                            }
                        )
            total_stockouts += stockouts
            store_counts[branch] = {
                "format": fmt,
                "ranged_skus": target,
                "stockouts": stockouts,
            }

    for market, skus in enumerate(lot_items):
        dc = f"DC{market + 1:02d}"
        if skus:
            with compressed_csv(
                root / "lots" / f"{dc}.csv.gz",
                "lot_id,sku_id,source_fdc_id,supplying_dc",
                counts,
            ) as lot:
                for sku in sorted(skus):
                    lot(f"{dc}-{sku},{sku},{items[sku][0]},{dc}")
    pairs = sum(counts[p] for p in counts if p.parent.name == "assortment")
    answer_key = root / "answer_key.json"
    answer_key.write_text(json.dumps(effective_examples, indent=2) + "\n")
    files = {
        str(path.relative_to(root)): {
            "rows": count,
            "bytes": path.stat().st_size,
            "sha256": sha(path),
        }
        for path, count in sorted(counts.items())
    }
    files[answer_key.name] = {
        "rows": len(effective_examples),
        "bytes": answer_key.stat().st_size,
        "sha256": sha(answer_key),
    }
    manifest = {
        "seed": seed,
        "snapshot_at": AS_OF,
        "source_manifest_sha256": sha(source / "manifest.json"),
        "generator_sha256": sha(Path(__file__)),
        "stores": stores,
        "distribution_centers": sum(bool(skus) for skus in lot_items),
        "price_zones": len(zones),
        "catalog_skus": len(items),
        "ranged_skus": len(listed_skus),
        "ranged_store_sku_pairs": pairs,
        "stockouts": total_stockouts,
        "store_formats": dict(Counter(rec["format"] for rec in store_counts.values())),
        "stores_detail": store_counts,
        "files": files,
    }
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stores", type=int, default=400)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    if not 1 <= args.stores <= 400 or args.output.exists():
        parser.error("Choose 1–400 stores and a new output directory")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".assortment-", dir=args.output.parent) as temp:
        root = Path(temp) / "release"
        root.mkdir()
        manifest = write_release(args.source, root, args.stores, args.seed)
        root.rename(args.output)
    print(
        json.dumps(
            {
                key: manifest[key]
                for key in (
                    "stores",
                    "distribution_centers",
                    "price_zones",
                    "ranged_skus",
                    "ranged_store_sku_pairs",
                    "stockouts",
                )
            }
        )
    )


if __name__ == "__main__":
    main()
