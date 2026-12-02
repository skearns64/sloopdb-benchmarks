"""Load Daybreak's raw catalogs and scenario into a fresh SloopDB namespace."""

import argparse
import csv
import hashlib
import math
import re
import sys
from base64 import b64encode
from collections import defaultdict
from datetime import datetime
from itertools import islice
from pathlib import Path
from time import monotonic, sleep
from urllib.parse import urlsplit

from catalog_fields import (
    CAMPAIGN_STORES,
    CLAIMS,
    DEMO_TIMEZONE,
    DEPARTMENTS,
    FEATURED,
    NUTRIENTS,
    PILOT_CATEGORIES,
    department_for,
    image_for,
    json_lines,
    pretty_label,
    product_title,
    serving_details,
)
from grocery import Market
from storefront_engine import Sloop, doc, packed, within
from storefront_vectors import DIMENSION, VECTOR_FIELD, VectorRelease


def lookup(path):
    if not path:
        return {}
    photos = {}
    valid_hosts = {
        "images.openfoodfacts.org",
        "openfoodfacts-images.s3.eu-west-3.amazonaws.com",
    }
    for row in json_lines(path):
        image, source = urlsplit(row["image"]), urlsplit(row["source_url"])
        gtin = row["gtin14"]
        if not (
            re.fullmatch(r"[0-9]{14}", gtin)
            and image.scheme == source.scheme == "https"
            and image.netloc in valid_hosts
            and source.netloc == "world.openfoodfacts.org"
        ):
            raise ValueError("Invalid product photo metadata")
        photos[gtin] = (row["image"], row["source_url"])
    return photos


def nutrition(release):
    if not all(
        (release / name).is_file() for name in ("nutrient.csv", "food_nutrient.csv")
    ):
        return {}
    with (release / "nutrient.csv").open(newline="", encoding="utf-8") as stream:
        units = {row["id"]: row["unit_name"].lower() for row in csv.DictReader(stream)}
    facts = defaultdict(dict)
    with (release / "food_nutrient.csv").open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            key, raw = row["nutrient_id"], row["amount"]
            if key in NUTRIENTS and key in units and raw:
                amount = float(raw)
                if math.isfinite(amount) and amount >= 0:
                    facts[row["fdc_id"]].setdefault(key, amount)
    return {
        fdc: [
            {"name": name, "amount": values[key], "unit": units[key]}
            for key, name in NUTRIENTS.items()
            if key in values
        ]
        for fdc, values in facts.items()
    }


def control(key, value):
    return doc(
        key,
        {"kind": "config", "store": "_control", "sku": key, "payload": value},
    )


def clock(now):
    result = datetime.fromisoformat(now)
    return result if result.tzinfo else result.replace(tzinfo=DEMO_TIMEZONE)


def shop_state(available, raw_available, cents, regular, offer=""):
    return {
        "available": available,
        "basket_available": raw_available,
        "availability": "in_stock" if available > 0 else "out_of_stock",
        "price_cents": cents,
        "list_cents": regular,
        "sale": cents < regular,
        "offer_id": offer,
    }


def prices_for(sku, department, offset, promoted):
    digest = hashlib.blake2s(sku.encode(), digest_size=8).digest()
    base, spread = {
        "Meat": (399, 1200),
        "Seafood": (499, 1600),
        "Produce": (119, 500),
        "Pantry": (119, 650),
        "Deli": (299, 800),
        "Frozen": (229, 850),
    }.get(department, (149, 700))
    regular = (base + int.from_bytes(digest[:2], "little") % spread) // 10 * 10 + 9
    regular += offset * (digest[3] % 4) * 10
    stock = digest[2 + offset] % 30 if digest[5 + offset] % 10 else 0
    discount = 1500 if digest[4] % 13 == 0 and not promoted else 0
    cents = (regular * (10000 - discount) + 5000) // 10000
    return stock, cents, regular


def current_offers(offers, now):
    return {
        (CAMPAIGN_STORES[code], row["item"]): row
        for row in offers
        if row["membership"] == "public"
        and "pickup" in row["channels"]
        and row["reward"]["mechanism"] == "percent_off"
        and within(now, row["starts"], row["ends"])
        for code in row["store_codes"]
        if code in CAMPAIGN_STORES
    }


def commercial(offers, clock_value, priced):
    active = current_offers(offers, clock_value)
    rows = {}
    for (store, sku), (stock, regular) in priced.items():
        offer = active.get((store, sku))
        discount = offer["reward"]["basis_points"] if offer else 0
        cents = (regular * (10000 - discount) + 5000) // 10000
        rows[f"{store}-{sku}"] = shop_state(
            stock, stock, cents, regular, offer["offer"] if offer else ""
        )
    return rows


def pilot_state(market):
    regular = {row["sku"]: row["cents"] for row in market.offers if row["zone"] == "*"}
    return {
        row["id"]: shop_state(
            row["available"] // 1000 if row["weighted"] else row["available"],
            row["available"],
            row["cents"],
            max(row["cents"], regular.get(row["sku"], 0)),
        )
        for row in market.listings()
    }


def pilot_rows(market, states, reviews):
    pilot = {row["id"]: row for row in market.skus}
    for sku, row in pilot.items():
        yield control(
            "product-" + sku,
            {
                "description": next(
                    f["description"]
                    for f in market.families
                    if f["id"] == row["family"]
                ),
                "ingredients": row["ingredients"],
                "reviews": reviews.get(sku, []),
            },
        )
    for row in market.listings():
        family = pilot[row["sku"]]["family"]
        priority = FEATURED.index(family) if family in FEATURED else len(FEATURED)
        unit = (
            "per kg"
            if row["weighted"]
            else f"{row['quantity']} {'ct' if row['unit'] == 'count' else row['unit']}"
        )
        values = {
            "kind": "pilot",
            **{
                key: row[key]
                for key in (
                    "store",
                    "sku",
                    "title",
                    "brand",
                    "department",
                    "role",
                    "gf_label",
                    "weighted",
                    "unit",
                    "quantity",
                )
            },
            "title_key": row["title"].casefold(),
            "search_body": " ".join(
                [row["brand"], row["description"], *row["ingredients"]]
            ),
            "family": family,
            "priority": priority + (0 if row["sku"].endswith("-1") else 20),
            "category": PILOT_CATEGORIES.get(row["role"], row["role"].title()),
            "diet_code": str(int(row["gf_label"] == "yes")),
            "payload": {
                "unit_label": unit,
                "image": image_for(row["department"], family),
                "price_source": "pilot",
            },
            **states[row["id"]],
        }
        yield doc(row["id"], values)


def branded_rows(
    release, editorial, photos, stores, departments, promote, offers, at, prices
):
    with (release / "retail_item_master.csv").open(
        newline="", encoding="utf-8"
    ) as stream:
        identities = {row["source_fdc_id"]: row for row in csv.DictReader(stream)}
    if editorial and editorial.is_dir():
        editorial = editorial / "descriptions.jsonl"
    written = (
        {str(row["fdc_id"]): row for row in json_lines(editorial)} if editorial else {}
    )
    facts = nutrition(release)
    active = current_offers(offers, at)
    seen = set()
    for label in json_lines(release / "supplier_labels.jsonl"):
        key = str(label["fdc_id"])
        item = identities[key]
        sku, gtin = item["retailer_item"], item["gtin14"]
        category = label["branded_food_category"].strip() or "Uncategorized"
        department = department_for(category)
        departments.add(department)
        title = product_title(item["display_name"])
        brand = pretty_label(label["brand_name"].strip())
        generated = written.get(key, {})
        description = generated.get("description", "")
        if generated and (generated["retailer_item"], generated["gtin14"]) != (
            sku,
            gtin,
        ):
            raise ValueError(f"Editorial identity mismatch for {sku}")
        if sku in seen:
            raise ValueError(f"Duplicate product {sku}")
        seen.add(sku)
        ingredients = label["ingredients"].strip()
        serving, basis = serving_details(label)
        details = {
            "description": description,
            "ingredients": [ingredients] if ingredients else [],
            "reviews": [],
            "source_url": f"https://fdc.nal.usda.gov/portal-data/external/{key}",
            "nutrition": facts.get(key, []) if basis else [],
        }
        if serving:
            details["serving_label"] = serving
        if details["nutrition"]:
            details["nutrition_basis"] = basis
        yield control("product-" + sku, details)
        visual = image_for(department)
        payload = {
            "unit_label": label.get("package_weight", "").strip(),
            "image": visual,
            "price_source": "simulated",
        }
        if photo := photos.get(gtin):
            payload.update(
                {
                    "fallback_image": visual,
                    "image": photo[0],
                    "photo_source_url": photo[1],
                }
            )
        diet = sum(
            1 << bit
            for bit, pattern in enumerate(CLAIMS)
            if re.search(r"(?:^|[,;:(]\s*)" + pattern, title, re.IGNORECASE)
        )
        attrs = {
            "kind": "listing",
            "sku": sku,
            "family": sku,
            "title": title,
            "title_key": title.casefold(),
            "search_body": f"{brand} {description}",
            "gtin": gtin,
            "brand": brand,
            "department": department,
            "category": category,
            "priority": 100,
            "weighted": False,
            "diet_code": str(diet),
            "payload": payload,
        }
        for index, store in enumerate(stores):
            stock, cents, regular = prices_for(
                sku, department, index, (store, sku) in promote
            )
            offer = active.get((store, sku))
            if (store, sku) in promote:
                prices[(store, sku)] = stock, regular
            if offer:
                cents = (
                    regular * (10000 - offer["reward"]["basis_points"]) + 5000
                ) // 10000
            state = shop_state(
                stock, stock, cents, regular, offer["offer"] if offer else ""
            )
            yield doc(f"{store}-{sku}", {**attrs, "store": store, **state})
    if len(seen) != len(identities):
        raise ValueError("The label feed does not cover the item master")


def rows(args):
    market = Market(args.snapshot)
    stores = {row["id"]: row for row in market.stores}
    review_rows = defaultdict(list)
    for r in market.reviews:
        if r["moderation"] == "published":
            review_rows[r["sku"]].append(
                {
                    key: r[key]
                    for key in ("stars", "text", "posted", "verified", "synthetic")
                }
            )
    departments = {row["department"] for row in market.families}
    circular, offers, bookings = [], [], []
    if args.catalog_release and args.commercial:
        circular, offers, bookings = (
            list(json_lines(args.commercial / path))
            for path in (
                "circular.jsonl",
                "loyalty_offers.jsonl",
                "media_bookings.jsonl",
            )
        )
    promote = {
        (CAMPAIGN_STORES[code], r["item"])
        for r in (*circular, *offers)
        for code in r["store_codes"]
        if code in CAMPAIGN_STORES
    }
    priced = {}
    initial = pilot_state(market)
    yield from pilot_rows(market, initial, review_rows)
    if args.catalog_release:
        yield from branded_rows(
            args.catalog_release,
            args.descriptions,
            lookup(args.packshots),
            stores,
            departments,
            promote,
            offers,
            clock(market.now),
            priced,
        )
    states = []
    for step in range(len(market.events) + 1):
        data = {
            "step": step,
            "now": clock(market.now).isoformat(),
            "local_now": market.now,
        }
        if step == 0:
            yield control("_timeline", data)
        states.append(
            (
                data,
                {
                    **pilot_state(market),
                    **commercial(offers, clock(market.now), priced),
                },
            )
        )
        market.advance()
    # Only patch identities whose state actually changes across the replay.
    mutable = {
        key
        for _, snapshot in states
        for key, value in snapshot.items()
        if value != states[0][1][key]
    }
    for data, snapshot in states:
        yield control(
            f"_step-{data['step']}",
            {**data, "patches": [doc(key, snapshot[key]) for key in sorted(mutable)]},
        )
    yield control(
        "_settings",
        {
            "meta": {
                "stores": [{"id": r["id"], "name": r["name"]} for r in stores.values()],
                "departments": [
                    {"name": name, "image": image_for(name)}
                    for name in DEPARTMENTS
                    if name in departments
                ],
                "default_store": next(iter(stores)),
                "featured": [family + "-1" for family in FEATURED],
                "stock_and_prices_simulated": True,
            },
            "ops_stores": list(stores.values()),
            "events": [row["label"] for row in market.events],
            "slots": market.slots,
            **(
                {"vectors": args.vector_release.manifest}
                if getattr(args, "vector_release", None)
                else {}
            ),
            "bookings": sorted(
                bookings, key=lambda row: (-(row["bid_cpc_cents"] or 0), row["flight"])
            ),
            "circular_categories": {
                r["flight"]: r["source_category"] for r in circular
            },
        },
    )


def write_batch(engine, batch, vectors):
    if vectors is None:
        engine.write("upsert", batch)
        return
    products, controls = [], []
    for document in batch:
        target = products if document["attributes"]["kind"] != "config" else controls
        target.append(document)
    if products:
        names = sorted({name for row in products for name in row["attributes"]})
        engine.call(
            ":writeDocuments",
            {
                "durability": "durable",
                "upsert_columns": {
                    "id": [row["id"] for row in products],
                    "attributes": {
                        name: [row["attributes"].get(name) for row in products]
                        for name in names
                    },
                    "packed_vectors": {
                        VECTOR_FIELD: {
                            "base64": b64encode(
                                vectors.batch(
                                    [row["attributes"]["sku"] for row in products]
                                )
                            ).decode(),
                            "dim": DIMENSION,
                            "row_count": len(products),
                        }
                    },
                },
            },
        )
    if controls:
        if (
            any(row["id"] == "_settings" for row in controls)
            and vectors.used != vectors.index.keys()
        ):
            raise ValueError("The vector release and storefront catalog differ")
        engine.write("upsert", controls)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--engine", required=True)
    parser.add_argument("--namespace", required=True)
    for arg in ("catalog-release", "descriptions", "commercial", "packshots"):
        parser.add_argument("--" + arg, type=Path)
    parser.add_argument(
        "--vectors", type=Path, help="embedding artifact from embed_storefront.py"
    )
    args = parser.parse_args()
    args.vector_release = VectorRelease(args.vectors) if args.vectors else None
    engine = Sloop(args.engine, args.namespace)
    engine.create(vectors=args.vector_release is not None)
    source = iter(rows(args))
    done = 0
    while batch := list(islice(source, 400)):
        write_batch(engine, batch, args.vector_release)
        done += len(batch)
        if done // 20000 != (done - len(batch)) // 20000:
            print(f"Loaded {done:,} documents", file=sys.stderr, flush=True)
    engine.call(":optimize", {"target_segments": 1})
    deadline = monotonic() + 180
    while monotonic() < deadline:
        stats = engine.call(":stats", method="GET")
        if (
            stats["readiness"]["optimized"]
            and stats["indexed_seq"] == stats["committed_seq"]
        ):
            break
        sleep(0.5)
    else:
        raise TimeoutError("SloopDB catalog optimization did not finish")
    engine.by_id("_settings")
    print(
        packed(
            {
                "documents": done,
                "readiness": stats["readiness"],
                "namespace": args.namespace,
            }
        )
    )


if __name__ == "__main__":
    main()
