"""Build a deterministic product source release from an unmodified FDC Branded CSV archive."""

import argparse
import csv
import hashlib
import heapq
import io
import json
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def gtin(raw):
    if len(raw) not in (8, 12, 13, 14) or not raw.isascii() or not raw.isdigit():
        return None
    text = raw.zfill(14)
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(text))
    return text if total % 10 == 0 else None


def rows(z, name):
    paths = [p for p in z.namelist() if Path(p).name == name]
    if len(paths) != 1:
        raise ValueError(f"expected exactly one {name}")
    with io.TextIOWrapper(z.open(paths[0]), encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def build(archive, dest, count, seed, as_of):
    if dest.exists() or count < 1:
        raise ValueError("choose a new destination and a positive count")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as temp, ZipFile(archive) as z:
        latest = {}
        for row in rows(z, "branded_food.csv"):
            if (
                row["market_country"] != "United States"
                or not row["available_date"]
                or row["available_date"] > as_of
            ):
                continue
            code = gtin(row["gtin_upc"])
            if not code:
                continue
            revision = (
                row["available_date"],
                int(row["fdc_id"]),
                row["discontinued_date"],
            )
            if code not in latest or revision > latest[code]:
                latest[code] = revision
        active = [
            code for code, (_, _, end) in latest.items() if not end or end > as_of
        ]
        if len(active) < count:
            raise ValueError(f"only {len(active)} eligible GTINs")
        sample = heapq.nsmallest(
            count,
            active,
            key=lambda key: hashlib.sha256(f"{seed}/{key}".encode()).digest(),
        )
        ids = {str(latest[code][1]): code for code in sample}
        stage = Path(temp) / "release"
        stage.mkdir()
        counts = {}
        with (stage / "supplier_labels.jsonl").open("w") as out:
            n = 0
            for row in rows(z, "branded_food.csv"):
                if row["fdc_id"] in ids:
                    print(json.dumps(row, ensure_ascii=False), file=out)
                    n += 1
            if n != count:
                raise ValueError("incomplete branded labels")
            counts[out.name.split("/")[-1]] = n
        with (stage / "retail_item_master.csv").open("w", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(
                [
                    "retailer_item",
                    "gtin14",
                    "source_fdc_id",
                    "display_name",
                    "published",
                ]
            )
            found = set()
            for row in rows(z, "food.csv"):
                key = row["fdc_id"]
                if key in ids:
                    if (
                        key in found
                        or not row["description"]
                        or row["publication_date"] > as_of
                    ):
                        raise ValueError(f"invalid selected food {key}")
                    found.add(key)
                    writer.writerow(
                        [
                            "G-" + ids[key],
                            ids[key],
                            key,
                            row["description"],
                            row["publication_date"],
                        ]
                    )
            if len(found) != count:
                raise ValueError("food master join is incomplete")
            counts["retail_item_master.csv"] = len(found)
        for table in ("nutrient", "food_nutrient"):
            path = stage / (table + ".csv")
            writer = None
            n = 0
            with path.open("w", newline="") as out:
                for row in rows(z, path.name):
                    if table == "food_nutrient" and row["fdc_id"] not in ids:
                        continue
                    if writer is None:
                        writer = csv.DictWriter(out, fieldnames=row.keys())
                        writer.writeheader()
                    writer.writerow(row)
                    n += 1
            counts[path.name] = n
        summary = {
            "generator_version": 1,
            "source_archive": archive.name,
            "source_sha256": sha(archive),
            "as_of": as_of,
            "seed": seed,
            "eligible_gtins": len(active),
            "files": {
                name: {
                    "rows": n,
                    "sha256": sha(stage / name),
                    "bytes": (stage / name).stat().st_size,
                }
                for name, n in counts.items()
            },
        }
        (stage / "manifest.json").write_text(json.dumps(summary, indent=2) + "\n")
        stage.rename(dest)
        print(json.dumps(counts))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("archive", type=Path)
    p.add_argument("destination", type=Path)
    p.add_argument("--count", type=int, default=500)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--as-of", type=date.fromisoformat, default=date(2025, 4, 24))
    args = p.parse_args()
    build(args.archive, args.destination, args.count, args.seed, args.as_of.isoformat())
