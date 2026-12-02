"""Generate a reusable, one-vector-per-product artifact for Daybreak."""

import argparse
import json
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from load_storefront import rows
from storefront_vectors import DIMENSION, MODEL, MODEL_REVISION, Encoder


def products(args):
    seen = set()
    for document in rows(args):
        item = document["attributes"]
        if item["kind"] not in ("pilot", "listing") or item["sku"] in seen:
            continue
        seen.add(item["sku"])
        text = " ".join(
            item[key] for key in ("title", "department", "category", "search_body")
        )
        yield item["sku"], text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--catalog-release", type=Path)
    parser.add_argument("--descriptions", type=Path)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--threads", type=int)
    parser.add_argument("--batch", type=int, default=96)
    args = parser.parse_args()
    if (
        (args.threads is not None and args.threads < 1)
        or args.batch < 1
        or args.output.exists()
    ):
        parser.error("Choose positive counts and a fresh output directory")
    args.commercial = args.packshots = None
    items = list(products(args))
    encoder = Encoder(args.model_dir, args.threads)
    start = monotonic()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".daybreak-vector-", dir=args.output.parent) as temp:
        target = Path(temp) / "release"
        target.mkdir()
        vectors = encoder.np.lib.format.open_memmap(
            target / "vectors.npy",
            mode="w+",
            dtype=encoder.np.float32,
            shape=(len(items), DIMENSION),
        )
        offset = 0
        source = iter(items)
        while batch := list(islice(source, args.batch)):
            vectors[offset : offset + len(batch)] = encoder.encode(
                [text for _, text in batch]
            )
            offset += len(batch)
            if offset // 5000 != (offset - len(batch)) // 5000 or offset == args.batch:
                elapsed = monotonic() - start
                print(
                    f"Embedded {offset:,}/{len(items):,} products in {elapsed:.1f}s",
                    flush=True,
                )
        vectors.flush()
        (target / "ids.json").write_text(json.dumps([key for key, _ in items]) + "\n")
        manifest = {
            "model": MODEL,
            "revision": MODEL_REVISION,
            "files": encoder.hashes,
            "dimension": DIMENSION,
            "rows": len(items),
        }
        (target / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        target.rename(args.output)
    print(json.dumps(manifest))


if __name__ == "__main__":
    main()
