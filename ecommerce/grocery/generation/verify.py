"""Check file hashes, identity coverage and nutrition joins for a generated product release."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path

from products import gtin, sha


def verify(path):
    manifest = json.loads((path / "manifest.json").read_text())
    counts = Counter()
    for file, meta in manifest["files"].items():
        if sha(path / file) != meta["sha256"]:
            raise ValueError(f"checksum mismatch in {file}")
    ids = {}
    with (path / "retail_item_master.csv").open() as f:
        for r in csv.DictReader(f):
            ids[r["source_fdc_id"]] = r["gtin14"]
            counts["retail_item_master.csv"] += 1
    if not len(set(ids.values())) == len(ids) == counts["retail_item_master.csv"]:
        raise ValueError("duplicate product identity")
    seen = set()
    categories = set()
    missing = Counter()
    with (path / "supplier_labels.jsonl").open() as f:
        for line in f:
            r = json.loads(line)
            key = r["fdc_id"]
            if key in seen or ids[key] != gtin(r["gtin_upc"]):
                raise ValueError(f"invalid label link for {key}")
            seen.add(key)
            if r["branded_food_category"]:
                categories.add(r["branded_food_category"])
            for field in ("package_weight", "ingredients", "brand_name"):
                if not r[field]:
                    missing[field] += 1
            counts["supplier_labels.jsonl"] += 1
    if seen != ids.keys():
        raise ValueError("label coverage mismatch")
    with (path / "nutrient.csv").open() as f:
        nutrients = set()
        for r in csv.DictReader(f):
            nutrients.add(r["id"])
            counts["nutrient.csv"] += 1
    with (path / "food_nutrient.csv").open() as f:
        for r in csv.DictReader(f):
            if r["fdc_id"] not in ids or r["nutrient_id"] not in nutrients:
                raise ValueError("orphan nutrient fact")
            counts["food_nutrient.csv"] += 1
    if any(counts[file] != meta["rows"] for file, meta in manifest["files"].items()):
        raise ValueError("row count mismatch")
    print(
        json.dumps(
            {"rows": counts, "source_categories": len(categories), "missing": missing}
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    verify(parser.parse_args().release)
