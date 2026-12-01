"""Check the complete grocery replay against its expected basket and optional live index."""

import argparse
import json
from pathlib import Path
from time import perf_counter

from engine import FIELDS, Index
from grocery import Market


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def check(path, index):
    market = Market(path)
    if index:
        index.create()
    # Expected subtotals include 500 g of avocados at $4.99/kg, rounded to $2.50.
    expected_elm = [
        (927, "t01-1"),
        (1007, "t02-1"),
        (1007, "t02-1"),
        (1007, "t02-1"),
        (927, "t01-1"),
        (957, "t01-1"),
    ]
    times = []
    for step, (elm_total, elm_tortilla) in enumerate(expected_elm):
        listings = market.listings()
        if index:
            index.sync(listings)
        for shop in market.stores:
            store = shop["id"]
            source = [r for r in listings if r["store"] == store]
            if index:
                started = perf_counter()
                rows = index.search(store)
                times.append(round(1000 * (perf_counter() - started), 2))
                expected = sorted(
                    [{k: r[k] for k in FIELDS} for r in source], key=lambda r: r["sku"]
                )
                require(
                    sorted(rows, key=lambda r: r["sku"]) == expected,
                    f"{store} listing mismatch at step {step}",
                )
            else:
                rows = source
            basket = market.basket(store, rows)
            tortilla = next(r for r in basket["items"] if r["sku"].startswith("t"))
            total = (
                elm_total
                if store == "elm"
                else 957
                if store == "hill" or step == 5
                else 927
            )
            require(
                basket["total"] == total and not basket["missing"],
                f"{store} subtotal or missing lines at {step}",
            )
            require(
                tortilla["sku"] == (elm_tortilla if store == "elm" else "t01-1"),
                f"{store} substitution at {step}",
            )
            require(
                basket["eligible"] == (store != "elm" or step != 5),
                f"{store} slot at {step}",
            )
        if step == 0:
            items = [
                r
                for r in listings
                if r["role"] != "tortillas" or r["gf_label"] != "yes"
            ]
            require(
                market.basket("elm", items)["missing"] == ["tortillas"],
                "unknown gluten label or wheat admitted",
            )
            if index:
                hits = index.search("elm", "tomatillo")
                require(
                    hits and hits[0]["sku"].startswith("s02-"),
                    "known product search missed tomatillo salsa",
                )
        market.advance()
    return {
        "backend": "SloopDB" if index else "local",
        "states": 6,
        "baskets_checked": 18,
        "store_query_ms": times,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot", type=Path)
    p.add_argument("--engine")
    p.add_argument("--namespace")
    args = p.parse_args()
    if bool(args.engine) != bool(args.namespace):
        p.error("supply both --engine and a new --namespace")
    print(
        json.dumps(
            check(
                args.snapshot,
                Index(args.engine, args.namespace) if args.engine else None,
            )
        )
    )
