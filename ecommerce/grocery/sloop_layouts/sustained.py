"""Pace a hot stock-and-price writer against previously verified USDA layouts."""

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from time import perf_counter

from compare import sample, summary
from scale import KINDS, editorial_manifest, mutate, new_client, search, source, verify

EXPECTED_FAILURES = (OSError, RuntimeError, ValueError, LookupError)


def workload(args, prefix, kind, expected, hot, base_delta):
    reader = new_client(args, prefix)
    writer = new_client(args, prefix)
    read_observations = []
    write_observations = {}
    failures = []
    stop = Event()
    window = {}

    def start():
        window["start"] = perf_counter()
        window["end"] = window["start"] + args.seconds

    gate = Barrier(2, action=start, timeout=5)

    def read():
        try:
            gate.wait()
            while not stop.is_set() and (began := perf_counter()) < window["end"]:
                result = search(reader, kind, args.store, args.term, args.category)
                completed = perf_counter()
                verify(*result, expected, hot=hot["sku"], allow_variant=True)
                read_observations.append(
                    {
                        "start_s": round(began - window["start"], 4),
                        "end_s": round(completed - window["start"], 4),
                        "latency_ms": round((completed - began) * 1000, 3),
                        "completed_inside_window": completed <= window["end"],
                    }
                )
        except EXPECTED_FAILURES as error:
            failures.append(f"reader: {error}")
            stop.set()

    acknowledged = 0

    def write():
        nonlocal acknowledged
        try:
            gate.wait()
            for tick in range(round(args.seconds * args.rate)):
                target = window["start"] + tick / args.rate
                if stop.wait(max(0, target - perf_counter())):
                    break
                if perf_counter() >= window["end"]:
                    break
                delta = (base_delta + tick + 1) % 2
                sample(
                    write_observations,
                    writer,
                    "stock_and_price_ack",
                    mutate,
                    writer,
                    kind,
                    hot,
                    args.store,
                    hot["available"] + delta,
                    hot["cents"] + 37 * delta,
                )
                acknowledged += 1
        except EXPECTED_FAILURES as error:
            failures.append(f"writer: {error}")
            stop.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        producer = executor.submit(write)
        consumer = executor.submit(read)
        producer.result()
        consumer.result()
    if not read_observations:
        failures.append("No completed reader observations")
    return {
        "searches": read_observations,
        "searches_completed_inside_window": sum(
            r["completed_inside_window"] for r in read_observations
        ),
        "searches_straddling_end": sum(
            not r["completed_inside_window"] for r in read_observations
        ),
        "writes_acknowledged": acknowledged,
        "logical_updates_per_second_of_scheduled_window": round(
            acknowledged / args.seconds, 3
        ),
        "writes": summary(write_observations),
        "failures": failures,
    }


def expected_at_base(expected, hot, delta):
    sku = hot["sku"]
    return {
        **expected,
        sku: {
            **expected[sku],
            "available": hot["available"] + delta,
            "cents": hot["cents"] + 37 * delta,
        },
    }


def run(args, report):
    prior = json.loads(args.evidence.read_text())
    prefix = prior["prefix"]
    if not re.fullmatch(r"market-scale-[0-9a-f]{10}", prefix) or "failure" in prior:
        raise ValueError(
            "Require a completed dedicated scale run as namespace evidence"
        )
    if set(prior["layouts"]) != set(KINDS) or prior["skus"] <= 0:
        raise ValueError("Require all three completed layouts with source rows")
    args.route = prior["route"]
    args.store = prior["store"]
    args.term = prior["term"]
    args.category = prior["category_filter"]
    editorial = editorial_manifest(args.release, args.descriptions)
    if editorial != prior.get("editorial"):
        raise ValueError("Editorial manifest does not match the initial run")
    manifest, records, _ = source(
        args.release, prior["skus"], args.descriptions, editorial
    )
    if manifest != prior["release"]:
        raise ValueError("USDA source manifest does not match the original run")
    expected = {
        fields["sku"]: {**fields, "available": stock[args.store], "cents": price}
        for fields, text, price, stock in records
        if stock.get(args.store, 0) > 0
        and args.term in text.split()
        and (not args.category or fields["department"] == args.category)
    }
    sku = prior["hot_sku"]
    hot = {
        **expected[sku],
        "stores": next(list(stock) for r, _, _, stock in records if r["sku"] == sku),
    }
    report.update(
        {
            "prefix": prefix,
            "health": prior["health"],
            "skus": prior["skus"],
            "store": args.store,
            "term": args.term,
            "hot_sku": sku,
            "expected_matches": len(expected),
            "seconds_per_layout": args.seconds,
            "target_logical_updates_per_second": args.rate,
            "source_manifest": manifest,
            "editorial": editorial,
            "command": [Path(sys.argv[0]).name, *sys.argv[1:]],
            "reader_clients": 1,
            "writer_clients": 1,
        }
    )
    for kind in KINDS:
        layout_prefix = f"{prefix}-{kind}"
        api = new_client(args, layout_prefix)
        if api.call(method="GET") != prior["health"]:
            raise ValueError("Loopback server identity differs from scale evidence")
        prior_layout = prior["layouts"][kind]
        base_delta = (
            prior_layout.get("mixed", {}).get("successful_logical_updates", 0) % 2
        )
        reference = expected_at_base(expected, hot, base_delta)
        before = search(
            api, kind, args.store, args.term, args.category, verify_all=True
        )
        verify(*before, reference, full=True)
        evidence = workload(args, layout_prefix, kind, expected, hot, base_delta)
        report["layouts"][kind] = evidence
        observed_delta = (base_delta + evidence["writes_acknowledged"]) % 2
        after = search(api, kind, args.store, args.term, args.category, verify_all=True)
        verify(*after, expected_at_base(expected, hot, observed_delta), full=True)
        evidence["verified_completed_write"] = {
            "available": hot["available"] + observed_delta,
            "cents": hot["cents"] + 37 * observed_delta,
        }
        if observed_delta != base_delta:
            mutate(
                api,
                kind,
                hot,
                args.store,
                hot["available"] + base_delta,
                hot["cents"] + 37 * base_delta,
            )
            restored = search(
                api, kind, args.store, args.term, args.category, verify_all=True
            )
            verify(*restored, reference, full=True)
        evidence["original_state_verified"] = True
        print(
            f"{kind}: {evidence['writes_acknowledged']} ACKs, "
            f"{evidence['searches_completed_inside_window']} searches inside window, "
            f"{evidence['searches_straddling_end']} straddling",
            file=sys.stderr,
            flush=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument(
        "evidence",
        type=Path,
        help="completed scale.py evidence for disposable namespaces",
    )
    parser.add_argument("--engine", default="http://127.0.0.1:41401")
    parser.add_argument("--seconds", type=int, default=70)
    parser.add_argument(
        "--descriptions",
        type=Path,
        help="same editorial release directory as the initial run",
    )
    parser.add_argument("--rate", type=int, default=10)
    args = parser.parse_args()
    if args.seconds <= 0 or args.rate <= 0:
        parser.error("seconds and rate must be positive")
    report = {"layouts": {}}
    try:
        run(args, report)
    except EXPECTED_FAILURES as error:
        report["failure"] = str(error)
    print(json.dumps(report, indent=2))
    if "failure" in report or any(
        layout["failures"] for layout in report["layouts"].values()
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()
