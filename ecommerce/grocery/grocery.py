"""Generate the Market Street grocery pilot and resolve a basket against its snapshot."""

import argparse
import csv
import hashlib
import json
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
NEEDS = {"tortillas": 12, "beans": 425, "salsa": 450, "avocado": 500}  # pieces or grams
BUDGET = 1100
START = "2025-06-11T16:00"
TABLES = (
    "stores",
    "families",
    "skus",
    "offers",
    "inventory",
    "reviews",
    "queries",
    "slots",
    "events",
)


def build(seed):
    rng = Random(seed)
    with (ROOT / "products.tsv").open() as f:
        products = list(csv.DictReader(f, delimiter="\t"))
    copy = {r["id"]: r for r in read_lines(ROOT / "copy.jsonl")}
    data = {key: [] for key in TABLES}
    data["stores"] = [
        {"id": key, "name": name, "zone": zone, "timezone": "America/Chicago"}
        for key, name, zone in [
            ("elm", "Elm Street", "central"),
            ("lake", "Lake Avenue", "central"),
            ("hill", "Hill Market", "west"),
        ]
    ]
    for idx, p in enumerate(products):
        fid = p["id"]
        words = copy[fid]
        data["families"].append(
            {
                "id": fid,
                "brand": p["brand"],
                "title": p["product"],
                "department": p["department"],
                "role": p["role"],
                "description": words["description"],
            }
        )
        data["queries"].append(
            {"family": fid, "query": words["query"], "source": "synthetic"}
        )
        for pack in [1] if p["unit"] == "kg" else [1, 2]:
            sku = f"{fid}-{pack}"
            # Grocery weights are integer grams; prices for loose goods are per kilogram.
            qty = 1000 if p["unit"] == "kg" else int(p["quantity"]) * pack
            data["skus"].append(
                {
                    "id": sku,
                    "family": fid,
                    "unit": "g" if p["unit"] == "kg" else p["unit"],
                    "quantity": qty,
                    "weighted": p["unit"] == "kg",
                    "gf_label": p["gf_label"],
                    "ingredients": p["ingredients"].split(";"),
                    "contains": list(filter(None, p["contains"].split(";"))),
                }
            )
            base = int(p["price_cents"])
            data["offers"].append(
                {
                    "sku": sku,
                    "zone": "*",
                    "cents": base if pack == 1 else base * 2 - 15,
                    "start": "2025-01-01",
                    "end": "2026-01-01",
                }
            )
            for loc in data["stores"]:
                if p["role"] not in NEEDS and rng.random() < 0.15:
                    continue
                qty_available = rng.randrange(0, 25) * (
                    1000 if p["unit"] == "kg" else 1
                )
                if p["role"] in NEEDS:
                    qty_available = 4000 if p["unit"] == "kg" else 8
                data["inventory"].append(
                    {
                        "store": loc["id"],
                        "sku": sku,
                        "on_hand": qty_available,
                        "reserved": 0,
                        "safety": 0,
                        "seq": 0,
                    }
                )
        data["reviews"].append(
            {
                "id": f"r{idx}",
                "sku": fid + "-1",
                "stars": 4 + (idx % 2),
                "text": words["review"],
                "moderation": "published",
                "verified": bool(idx % 4),
                "posted": "2025-06-01",
                "synthetic": True,
            }
        )
    data["offers"].append(
        {
            "sku": "t01-1",
            "zone": "central",
            "cents": 249,
            "start": "2025-06-11T08:00",
            "end": "2025-06-11T17:00",
        }
    )
    first = next(
        r for r in data["inventory"] if (r["store"], r["sku"]) == ("elm", "t01-1")
    )
    first.update(on_hand=3, reserved=1, safety=1)
    data["slots"] = [
        {
            "id": s["id"] + "-1800",
            "store": s["id"],
            "mode": "pickup",
            "end": "2025-06-11T18:00",
            "cutoff": "2025-06-11T17:00" if s["id"] == "elm" else "2025-06-11T17:30",
            "remaining": 3,
        }
        for s in data["stores"]
    ]

    def inventory_event(seq, hand, held, label):
        return {
            "kind": "inventory",
            "store": "elm",
            "sku": "t01-1",
            "seq": seq,
            "on_hand": hand,
            "reserved": held,
            "label": label,
        }

    data["events"] = [
        inventory_event(1, 3, 2, "Reserve last pack"),
        inventory_event(1, 3, 2, "Redeliver reservation"),
        inventory_event(0, 3, 1, "Deliver stale count"),
        inventory_event(2, 15, 2, "Receive twelve packs"),
        {
            "kind": "clock",
            "now": "2025-06-11T17:00",
            "label": "Reach Elm pickup cutoff",
        },
    ]
    return data


def read_lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def generate(dest, seed):
    if dest.exists():
        raise ValueError(f"choose a new snapshot path: {dest}")
    data = build(seed)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "snapshot"
        stage.mkdir()
        manifest = {"version": 1, "seed": seed, "start": START, "tables": {}}
        for key, rows in data.items():
            payload = "".join(
                json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows
            ).encode()
            (stage / f"{key}.jsonl").write_bytes(payload)
            manifest["tables"][key] = {
                "rows": len(rows),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        stage.rename(dest)


class Market:
    def __init__(self, path):
        self.manifest = json.loads((path / "manifest.json").read_text())
        for table in TABLES:
            file = path / (table + ".jsonl")
            if (
                hashlib.sha256(file.read_bytes()).hexdigest()
                != self.manifest["tables"][table]["sha256"]
            ):
                raise ValueError(f"checksum mismatch: {table}")
            setattr(self, table, read_lines(file))
        self.now = self.manifest["start"]
        self.step = 0

    def advance(self):
        if self.step == len(self.events):
            return
        event = self.events[self.step]
        if event["kind"] == "clock":
            self.now = event["now"]
        else:
            row = next(
                r
                for r in self.inventory
                if r["store"] == event["store"] and r["sku"] == event["sku"]
            )
            if event["seq"] > row["seq"]:
                row.update({k: event[k] for k in ("on_hand", "reserved", "seq")})
        self.step += 1

    def listings(self):
        sku_by_id = {s["id"]: s for s in self.skus}
        families = {p["id"]: p for p in self.families}
        zones = {s["id"]: s["zone"] for s in self.stores}
        offers = {
            (o["sku"], o["zone"]): o["cents"]
            for o in self.offers
            if o["start"] <= self.now < o["end"]
        }
        rows = []
        for inv in self.inventory:
            sku = sku_by_id[inv["sku"]]
            family = families[sku["family"]]
            offer = offers.get((sku["id"], zones[inv["store"]]), offers[sku["id"], "*"])
            rows.append(
                {
                    **family,
                    **sku,
                    **inv,
                    "id": inv["store"] + "-" + sku["id"],
                    "cents": offer,
                    "available": max(
                        0, inv["on_hand"] - inv["reserved"] - inv["safety"]
                    ),
                }
            )
        return rows

    def basket(self, store, rows):
        selected, missing = [], []
        for role, need in NEEDS.items():
            candidates = []
            for row in rows:
                if (
                    row["store"] != store
                    or row["role"] != role
                    or row["gf_label"] != "yes"
                ):
                    continue
                packs = int(
                    (Decimal(need) / row["quantity"]).to_integral_value(
                        rounding=ROUND_CEILING
                    )
                )
                take = need if row["weighted"] else packs
                if row["available"] < take:
                    continue
                cost = Decimal(take * row["cents"]) / (
                    row["quantity"] if row["weighted"] else 1
                )
                cents = int(cost.quantize(Decimal(1), rounding=ROUND_HALF_UP))
                candidates.append((cents, row["sku"], take, row))
            if candidates:
                cents, sku, take, row = min(candidates, key=lambda v: v[:2])
                selected.append(
                    {
                        "sku": sku,
                        "title": row["title"],
                        "take": take,
                        "unit": "g" if row["weighted"] else "pack",
                        "cents": cents,
                    }
                )
            else:
                missing.append(role)
        slot = next(
            (
                s["id"]
                for s in self.slots
                if s["store"] == store and self.now < s["cutoff"] and s["remaining"] > 0
            ),
            None,
        )
        total = sum(r["cents"] for r in selected)
        return {
            "items": selected,
            "missing": missing,
            "total": total,
            "budget": BUDGET,
            "slot": slot,
            "eligible": not missing and bool(slot) and total <= BUDGET,
        }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()
    generate(args.directory, args.seed)
