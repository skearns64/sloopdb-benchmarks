"""Generate and freeze a synthetic editorial sample using a local chat endpoint."""

import argparse
import csv
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
BRIEF = """Write fictional grocery catalog copy grounded only in the supplied record.
Return a JSON object with description (one short merchandising sentence), review
(one first-person sentence about how the product was used), and query (one short
natural shopper search). Use plain English. Avoid claims about health, dietary
status, allergens, farming practices, certification, discounts, quantities or
packaging. Do not add ingredients. Vary the language with the product."""


ANGLES = (
    "a hurried weeknight cook",
    "a shopper comparing two similar items",
    "a shopper planning lunch",
    "a shopper stocking a shared kitchen",
    "someone shopping for a small gathering",
)
STYLES = (
    "concise and concrete",
    "informal, slightly telegraphic",
    "practical and specific",
)


def generate(endpoint, model, facts, index, attempt):
    direction = (
        f"Shopper perspective: {ANGLES[index % len(ANGLES)]}. "
        f"Voice: {STYLES[(index // len(ANGLES)) % len(STYLES)]}. Make the review specific to this item. "
        "Avoid stock phrases like 'classic base', 'favorite meals', or 'I used these'."
    )

    if attempt:
        direction += " Focus description only on culinary use; omit sizes, container types and production methods."
    body = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": BRIEF + "\n" + direction + "\n" + json.dumps(facts),
            }
        ],
        "temperature": 0.6,
        "seed": 42 + index + 100 * attempt,
        "max_tokens": 512,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_object"},
    }
    req = Request(
        endpoint.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(req, timeout=150) as response:
        raw = json.load(response)
    result = json.loads(raw["choices"][0]["message"]["content"])
    for name in ("description", "review", "query"):
        if (
            not isinstance(result.get(name), str)
            or not 2 <= len(result[name].strip()) <= 500
        ):
            raise ValueError(f"invalid {name} for {facts['id']}")
    unsupported = r"\b(organic|certified|gluten.free|allergen.free|vine.ripened|package|bag|bottle|kilogram|dozen|canned|non.gmo)\b"
    if re.search(
        unsupported, result["description"] + " " + result["query"], re.IGNORECASE
    ):
        raise ValueError("unsupported family claim")
    return {key: result[key].strip() for key in ("description", "review", "query")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--endpoint", required=True, help="local OpenAI-compatible /v1 base"
    )
    parser.add_argument("--model", required=True, help="served model ID")
    args = parser.parse_args()
    # Stage each accepted record for same-input resume after interruption.
    facts_file = ROOT / "products.tsv"
    digest = hashlib.sha256(
        facts_file.read_bytes() + Path(__file__).read_bytes() + args.model.encode()
    ).hexdigest()
    with facts_file.open() as f:
        facts = list(csv.DictReader(f, delimiter="\t"))
    cache = args.output.parent / (".copy-cache-" + digest)
    cache.mkdir(exist_ok=True, parents=True)
    with args.output.with_suffix(".partial").open("w") as out:
        for index, row in enumerate(facts):
            path = cache / (row["id"] + ".json")
            if not path.exists():
                for attempt in range(4):
                    try:
                        record = dict(
                            id=row["id"],
                            **generate(args.endpoint, args.model, row, index, attempt),
                        )
                        break
                    except ValueError:
                        if attempt == 3:
                            raise

                path.with_suffix(".tmp").write_text(
                    json.dumps(record, ensure_ascii=False)
                )
                os.replace(path.with_suffix(".tmp"), path)
            print(path.read_text(), file=out)
    os.replace(args.output.with_suffix(".partial"), args.output)
