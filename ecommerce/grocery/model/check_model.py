"""Exercise the relational contract and reconcile the small raw trading example."""

import csv
import json
import sqlite3
from datetime import datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def records(name):
    path = ROOT / "examples" / name
    with path.open() as stream:
        if path.suffix == ".csv":
            return list(csv.DictReader(stream))
        return [json.loads(line) for line in stream]


def instant(text):
    return datetime.fromisoformat(text).timestamp()


def display(
    booking,
    now,
    *,
    store="014",
    term="easy taco night",
    category=None,
    eligible_stock=1,
    hard_filters_pass=True,
    spent=0,
):
    """One approved booking with one featured item, in a web pickup request."""
    item = booking["products"][0]
    if booking["approval"] != "approved" or store not in booking["store_codes"]:
        return False
    if not (
        instant(booking["start"]) <= now < instant(booking["end"])
        and instant(item["feature_from"]) <= now < instant(item["feature_until"])
    ):
        return False
    if eligible_stock <= 0 or not hard_filters_pass or spent >= booking["budget_cents"]:
        return False
    if category is not None:
        return any(
            category == c["path"]
            or (c["descendants"] and category.startswith(c["path"] + "/"))
            for c in booking["browse_categories"]
        )
    words = term.casefold().split()

    def matches(rule):
        tokens = rule["text"].casefold().split()
        if rule["match"] == "exact":
            return words == tokens
        return any(words[i : i + len(tokens)] == tokens for i in range(len(words)))

    rules = [r for r in booking["search_terms"] if matches(r)]
    return any(r["include"] for r in rules) and all(r["include"] for r in rules)


def line_total(price, offer, count, when, member=False, clipped_at=None, store="014"):
    """Example pickup quote for the one per-pack, clipped offer in the extract."""
    cents = int(Decimal(price["amount_usd"]) * 100)
    reward = offer["reward"]
    qualifies = (
        store in offer["stores"]
        and price["item_no"] in offer["item_numbers"]
        and price["channel"] == offer["channel"]
        and instant(offer["start"]) <= when < instant(offer["end"])
        and (not offer["requires"]["active_member"] or member)
        and (
            not offer["requires"]["clipped_before_checkout"]
            or (clipped_at is not None and clipped_at <= when)
        )
    )
    uses = min(count, reward["limit_per_basket"]) if qualifies else 0
    return cents * count - uses * reward["cents_off"]


def check():
    db = sqlite3.connect(":memory:")
    for file in ("catalog.sql", "retail.sql", "trading.sql", "campaign.sql"):
        db.executescript((ROOT / file).read_text())
    # Prepare inserts for every relation so SQLite checks composite FK declarations too.
    tables = [
        row[0]
        for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")
    ]
    for table in tables:
        db.execute(f'EXPLAIN INSERT INTO "{table}" DEFAULT VALUES')
    assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)
    (vendor,) = records("vendor_items.csv")
    (item,) = records("item_master.csv")
    (inbound,) = records("receiving.csv")
    (label,) = records("label_feed.jsonl")
    (booking,) = records("media_booking.jsonl")
    (deal,) = records("loyalty_offers.jsonl")
    (price,) = records("price_book.csv")
    sale, discount = records("pos_journal.jsonl")
    clip, redeem = records("loyalty_activity.jsonl")
    assert (
        item["vendor_item"]
        == vendor["item_no"]
        == label["item"]
        == inbound["supplier_item"]
        == booking["products"][0]["vendor_item"]
    )
    assert item["shelf_upc"] == sale["scanned"] == vendor["each_upc"]
    assert (
        label["revision"] == inbound["spec_revision"]
        and "Gluten Free" in label["claims_as_printed"]
    )
    assert label["contains_statement"] is None
    assert (
        int(inbound["received_cases"]) * int(vendor["case_pack"])
        - int(inbound["damaged_eaches"])
        == 23
    )
    assert (
        item["item_no"] == price["item_no"] and item["item_no"] in deal["item_numbers"]
    )
    assert int(Decimal(price["amount_usd"]) * 100) == sale["gross_cents"]
    assert discount["offer"] == clip["offer"] == redeem["offer"] == deal["offer"]
    assert (
        clip["member"] == redeem["member"] and redeem["order"] == sale["pickup_order"]
    )
    assert instant(clip["at"]) < instant(sale["time"]) < instant(deal["end"])
    assert sale["gross_cents"] + discount["amount_cents"] == 279
    assert (
        redeem["savings_cents"]
        == -discount["amount_cents"]
        == deal["reward"]["cents_off"]
    )
    start = instant(booking["products"][0]["feature_from"])
    end = instant(booking["end"])
    assert (
        not display(booking, start - 1)
        and display(booking, start)
        and not display(booking, end)
    )
    assert display(booking, start, category="Bakery/Tortillas/Corn")
    for args in (
        {"term": "taco night taco seasoning"},
        {"term": "taco nightly"},
        {"category": "Bakery/TortillasX"},
        {"store": "015"},
        {"eligible_stock": 0},
        {"hard_filters_pass": False},
        {"spent": 5000},
    ):
        assert not display(booking, start, **args)
    assert instant(deal["start"]) < start < end < instant(deal["end"])
    clipped = instant(clip["at"])
    assert display(booking, clipped) and line_total(price, deal, 1, clipped) == 329
    assert line_total(price, deal, 1, clipped, member=True) == 329
    assert line_total(price, deal, 1, clipped, member=True, clipped_at=clipped) == 279
    assert line_total(price, deal, 2, clipped, member=True, clipped_at=clipped) == 608
    assert line_total(price, deal, 1, end, member=True, clipped_at=clipped) == 279
    assert (
        line_total(
            price, deal, 1, instant(deal["end"]), member=True, clipped_at=clipped
        )
        == 329
    )
    db.close()
    print(
        f"{len(tables)} relations loaded. Source identity, stock, receipt and campaign examples passed."
    )


if __name__ == "__main__":
    check()
