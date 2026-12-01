"""Generate one simulated weekly circular, loyalty and retail-media booking feed."""

import argparse
import csv
import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from products import sha

# Merchandise category, navigation path, positive shopper phrase, negative phrase
AISLES = {
    "Cheese": ("Dairy/Cheese", "cheese board", "cheese knives"),
    "Dips & Salsa": ("Pantry/Dips and salsa", "taco night", "taco seasoning"),
    "Breads & Buns": ("Bakery/Bread", "sandwich bread", "bread flour"),
    "Pasta by Shape & Type": ("Pantry/Pasta", "pasta dinner", "pasta sauce"),
    "Ice Cream & Frozen Yogurt": ("Frozen/Desserts", "frozen dessert", "dessert bowls"),
    "Yogurt": ("Dairy/Yogurt", "breakfast yogurt", "yogurt maker"),
    "Cookies & Biscuits": ("Bakery/Cookies", "cookie platter", "cookie cutters"),
    "Salad Dressing & Mayonnaise": (
        "Pantry/Dressings",
        "salad dressing",
        "salad spinner",
    ),
}


def generate(source, dest, per_aisle, seed):
    if dest.exists() or per_aisle < 1:
        raise ValueError("choose a new path and positive per-aisle count")
    manifest = json.loads((source / "manifest.json").read_text())
    if (
        sha(source / "supplier_labels.jsonl")
        != manifest["files"]["supplier_labels.jsonl"]["sha256"]
    ):
        raise ValueError("label source digest mismatch")
    if (
        sha(source / "retail_item_master.csv")
        != manifest["files"]["retail_item_master.csv"]["sha256"]
    ):
        raise ValueError("item master digest mismatch")
    with (source / "retail_item_master.csv").open() as f:
        items = {r["source_fdc_id"]: r for r in csv.DictReader(f)}
    pools = {category: [] for category in AISLES}
    with (source / "supplier_labels.jsonl").open() as f:
        for line in f:
            r = json.loads(line)
            category = r["branded_food_category"]
            if category in pools and r["brand_owner"]:
                item = items[r["fdc_id"]]
                priority = hashlib.sha256(
                    f"{seed}/{item['retailer_item']}".encode()
                ).digest()
                pools[category].append((priority, item))
    start = datetime(2025, 6, 11, tzinfo=ZoneInfo("America/Chicago"))
    end = start + timedelta(days=7)
    bookings, offers, circular = [], [], []
    for category, (path, phrase, exclude) in AISLES.items():
        if len(pools[category]) < per_aisle:
            raise ValueError(
                f"{category} contains fewer than {per_aisle} eligible items"
            )
        for index, (_, item) in enumerate(sorted(pools[category])[:per_aisle]):
            sku = item["retailer_item"]
            kind = index % 4
            # Each group of four has a deal-only, feature-only, linked and editorial item.
            stores = ["014", "015"] if index % 2 == 0 else ["014"]
            initiative = "AD-" + start.date().isoformat()
            deal_id = "LC-" + sku if kind in (0, 2) else None
            base = {
                "initiative": initiative,
                "item": sku,
                "store_codes": stores,
                "starts": start.isoformat(),
                "ends": end.isoformat(),
                "category": path,
                "simulated": True,
            }
            if deal_id:
                offers.append(
                    {
                        **base,
                        "offer": deal_id,
                        "membership": "clipped" if kind == 2 else "public",
                        "reward": {
                            "mechanism": "percent_off",
                            "basis_points": 1000 if kind == 0 else 1500,
                            "limit": 2,
                        },
                        "channels": ["pickup", "delivery"],
                        "stack_group": "weekly-item",
                        "qualifying_units": 1,
                    }
                )
            if kind != 0:
                bookings.append(
                    {
                        **base,
                        "flight": "FL-" + sku,
                        "purpose": "weekly_feature",
                        "state": "approved",
                        "kind": "sponsored" if kind in (1, 2) else "retailer_feature",
                        "product_placement": {
                            "featured_sku": sku,
                            "creative_ref": "CR-" + sku,
                            "required_deal": deal_id,
                            "feature_from": (start + timedelta(hours=8)).isoformat(),
                            "feature_until": (end - timedelta(hours=4)).isoformat(),
                        },
                        "search": {
                            "positive": [
                                {"phrase": phrase, "match": "phrase"},
                                {"phrase": item["display_name"], "match": "exact"},
                            ],
                            "negative": [{"phrase": exclude, "match": "phrase"}],
                            "placement": "web.search.grid",
                        },
                        "browse": {
                            "category": path,
                            "descendants": True,
                            "placement": "web.category.carousel",
                        },
                        "fulfillment": ["pickup", "delivery"],
                        "bid_cpc_cents": 25 if kind in (1, 2) else None,
                        "flight_budget_cents": 5000 if kind in (1, 2) else None,
                    }
                )
            circular.append(
                {
                    **base,
                    "title": item["display_name"],
                    "source_category": category,
                    "offer": deal_id,
                    "flight": "FL-" + sku if kind != 0 else None,
                }
            )
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "release"
        stage.mkdir()
        files = {}
        for name, records in [
            ("circular", circular),
            ("loyalty_offers", offers),
            ("media_bookings", bookings),
        ]:
            p = stage / (name + ".jsonl")
            p.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
            files[p.name] = {"rows": len(records), "sha256": sha(p)}
        (stage / "manifest.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "product_manifest_sha256": sha(source / "manifest.json"),
                    "seed": seed,
                    "files": files,
                },
                indent=2,
            )
            + "\n"
        )
        stage.rename(dest)
    print({key: v["rows"] for key, v in files.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-aisle", type=int, default=4)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    generate(args.source, args.output, args.per_aisle, args.seed)
