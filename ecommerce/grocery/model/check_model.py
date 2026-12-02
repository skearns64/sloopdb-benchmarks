"""Exercise the relational contract and reconcile the small raw trading example."""

import csv
import json
import re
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


def split_declarations(body):
    """Split a reference table only at commas between column declarations."""
    start = depth = 0
    quoted = False
    for index, char in enumerate(body):
        if char == "'":
            quoted = not quoted
        elif not quoted and char == "(":
            depth += 1
        elif not quoted and char == ")":
            depth -= 1
        elif not quoted and depth == 0 and char == ",":
            yield body[start:index].strip()
            start = index + 1
        if depth < 0:
            raise ValueError("Unbalanced declaration")
    if depth or quoted:
        raise ValueError("Unclosed declaration")
    yield body[start:].strip()


def check_relations():
    schemas = []
    for file in ("catalog.sql", "retail.sql", "trading.sql", "campaign.sql"):
        ddl = re.sub(r"(?m)^--[^\n]*", "", (ROOT / file).read_text())
        for statement in filter(str.strip, ddl.split(";")):
            match = re.fullmatch(
                r"\s*CREATE TABLE (\w+)\s*\((.*)\)\s*", statement, re.DOTALL
            )
            if not match:
                raise ValueError(f"Unexpected table declaration in {file}")
            schemas.append(match.groups())

    def names(text):
        return tuple(name.strip() for name in text.split(","))

    tables, references = {}, []
    for table, body in schemas:
        if table in tables:
            raise ValueError(f"Repeated table {table}")
        columns, unique, primary = {}, set(), ()
        for clause in split_declarations(body):
            if match := re.fullmatch(r"(PRIMARY KEY|UNIQUE)\s*\(([^()]*)\)", clause):
                key = names(match[2])
                if match[1] == "PRIMARY KEY":
                    primary = key
                else:
                    unique.add(key)
                continue
            if clause.startswith("CHECK"):
                continue
            if match := re.match(r"FOREIGN KEY\s*\(([^()]*)\)", clause):
                local = names(match[1])
            else:
                match = re.match(r"(\w+)\s+(TEXT|INTEGER|REAL)\b", clause)
                if not match or match[1] in columns:
                    raise ValueError(f"Invalid column in {table}: {clause}")
                column, kind = match.groups()
                columns[column] = kind
                local = (column,)
                if "PRIMARY KEY" in clause:
                    primary = local
                if "UNIQUE" in clause:
                    unique.add(local)
            if match := re.search(r"\bREFERENCES\s+(\w+)(?:\s*\(([^()]*)\))?", clause):
                references.append(
                    (table, local, match[1], names(match[2]) if match[2] else ())
                )
        keys = unique | {primary}
        if not primary or any(not set(key) <= columns.keys() for key in keys):
            raise ValueError(f"Invalid reference keys in {table}")
        tables[table] = columns, primary, keys

    for table, local, target, remote in references:
        if target not in tables:
            raise ValueError(f"{table} refers to missing table {target}")
        target_columns, target_primary, target_keys = tables[target]
        remote = remote or target_primary
        columns = tables[table][0]
        if (
            not set(local) <= columns.keys()
            or remote not in target_keys
            or tuple(columns[key] for key in local)
            != tuple(target_columns[key] for key in remote)
        ):
            raise ValueError(f"Invalid foreign key {table}{local} -> {target}{remote}")
    return len(tables)


def check():
    relations = check_relations()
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
    print(
        f"{relations} relation declarations checked. Source identity, stock, receipt and campaign examples passed."
    )


if __name__ == "__main__":
    check()
