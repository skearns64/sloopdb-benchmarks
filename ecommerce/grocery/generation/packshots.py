"""Join USDA retail item GTINs to selected front thumbnails in an OFF CSV export."""

import argparse
import csv
import gzip
import json
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from products import gtin, sha

FRONT = re.compile(
    r"https://images\.openfoodfacts\.org/images/products/"
    r"(?P<barcode>[0-9]{8}|[0-9]{3}/[0-9]{3}/[0-9]{3}/[0-9]{4,5})/"
    r"front(?:_[a-z]{2,3})?\.[0-9]+\.(100|200|400)\.jpg"
)
IMAGE_COLUMNS = (
    "image_front_small_url",
    "image_small_url",
    "image_front_url",
    "image_url",
)


def read_items(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {row["gtin14"] for row in csv.DictReader(stream)}


def join(items, export):
    matches = {}
    seen = set()
    with gzip.open(export, mode="rt", encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, delimiter="\t")
        header = next(rows)
        code_column = header.index("code")
        image_columns = [
            header.index(field) for field in IMAGE_COLUMNS if field in header
        ]
        if not image_columns:
            raise ValueError("OFF export does not have any front-image URL columns")

        for row in rows:
            if not row:
                continue
            code = row[code_column]
            # Membership in the validated USDA master is the cheap prefilter.
            key = code.zfill(14)
            if key not in items or gtin(code) != key:
                continue
            seen.add(key)
            for priority, column in enumerate(image_columns):
                image = row[column]
                match = FRONT.fullmatch(image)
                if not match or match["barcode"].replace("/", "").zfill(14) != key:
                    continue
                # Resolve duplicate equivalent UPC/EAN spellings deterministically.
                association = (priority, image, code)
                if key not in matches or association < matches[key]:
                    matches[key] = association
                break
    return matches, len(seen)


def write_overlay(path, matches):
    with TemporaryDirectory(prefix="packshots-", dir=path.parent) as stage:
        output = Path(stage) / "overlay.jsonl"
        with output.open("w", encoding="utf-8") as stream:
            for key, (_, image, code) in sorted(matches.items()):
                row = {
                    "gtin14": key,
                    "image": image,
                    "source_url": f"https://world.openfoodfacts.org/product/{code}",
                }
                stream.write(json.dumps(row, separators=(",", ":")) + "\n")
        output.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "item_master", type=Path, help="USDA release retail_item_master.csv"
    )
    parser.add_argument(
        "off_export", type=Path, help="official OFF gzip-compressed TSV export"
    )
    parser.add_argument("output", type=Path, help="destination JSONL overlay")
    args = parser.parse_args()
    if args.output.resolve() in (args.item_master.resolve(), args.off_export.resolve()):
        parser.error("output must be separate from inputs")

    csv.field_size_limit(sys.maxsize)
    items = read_items(args.item_master)
    if not items or any(gtin(key) != key for key in items):
        raise ValueError("USDA item master contains missing or invalid GTIN-14 values")
    matches, overlap = join(items, args.off_export)
    write_overlay(args.output, matches)
    print(
        json.dumps(
            {
                "item_master_sha256": sha(args.item_master),
                "off_export_sha256": sha(args.off_export),
                "output_sha256": sha(args.output),
                "item_master_distinct": len(items),
                "off_matches_before_photo_filter": overlap,
                "selected_front_thumbnails": len(matches),
                "coverage_pct": round(len(matches) / len(items) * 100, 2),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
