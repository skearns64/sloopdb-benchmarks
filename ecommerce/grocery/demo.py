"""Serve Daybreak Market and its live operations demo on loopback."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import parse_qs, urlsplit

from engine import Index
from grocery import ROOT, Market
from shop_catalog import ShopCatalog

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
}


def load_packshots(path):
    if not path:
        return {}
    images = {}
    hosts = {
        "images.openfoodfacts.org",
        "openfoodfacts-images.s3.eu-west-3.amazonaws.com",
    }
    with path.open() as stream:
        for line in stream:
            row = json.loads(line)
            image = urlsplit(row["image"])
            source = urlsplit(row["source_url"])
            gtin = row["gtin14"]
            if not (
                len(gtin) == 14
                and gtin.isascii()
                and gtin.isdigit()
                and image.scheme == "https"
                and image.netloc in hosts
                and source.scheme == "https"
                and source.netloc == "world.openfoodfacts.org"
            ):
                raise ValueError("Invalid product photo metadata")
            images["G-" + gtin] = (row["image"], row["source_url"])
    return images


def attach_photos(response, photos):
    cards = [response["product"]] if response.get("product") else []
    for key in ("items", "placements", "recommendations"):
        cards.extend(response.get(key, []))
    for card in cards:
        if photo := photos.get(card["id"]):
            card["fallback_image"] = card["image"]
            card["image"], card["photo_source_url"] = photo
    return response


def serve(
    path,
    port,
    index,
    release=None,
    cache=None,
    descriptions=None,
    commercial=None,
    packshots=None,
):
    photos = load_packshots(packshots)
    market = Market(path)
    catalog = ShopCatalog(
        path, release, cache, descriptions=descriptions, commercial=commercial
    )
    lock = RLock()
    if index:
        index.create()
        index.sync(market.listings())
        if release is None:
            catalog.engine_search = index.search

    routes = {
        "/api/shop/meta": lambda _: catalog.meta(),
        "/api/shop/search": catalog.search,
        "/api/shop/suggest": catalog.suggest,
        "/api/shop/product": catalog.product,
        "/api/shop/recommend": catalog.recommend,
    }

    class Grocery(BaseHTTPRequestHandler):
        def send_data(self, value, code=200):
            self.send_bytes(
                json.dumps(value, ensure_ascii=False).encode(), "application/json", code
            )

        def send_bytes(self, payload, content_type, code=200):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path in ("/ops", "/ops/"):
                return self.send_bytes(
                    (ROOT / "index.html").read_bytes(), STATIC_TYPES[".html"]
                )
            if url.path in ("/", "/shop", "/shop/") or url.path.startswith("/shop/"):
                base = (ROOT / "shop").resolve()
                name = (
                    "index.html"
                    if url.path in ("/", "/shop", "/shop/")
                    else url.path.removeprefix("/shop/")
                )
                target = (base / name).resolve()
                if (
                    not target.is_relative_to(base)
                    or target.suffix not in STATIC_TYPES
                    or not target.is_file()
                ):
                    return self.send_data({"error": "Unknown storefront asset"}, 404)
                return self.send_bytes(target.read_bytes(), STATIC_TYPES[target.suffix])
            with lock:
                return self.get_dynamic(url)

        def get_dynamic(self, url):
            if url.path in routes:
                try:
                    result = routes[url.path](parse_qs(url.query, max_num_fields=100))
                    return self.send_data(
                        attach_photos(result, photos) if photos else result
                    )
                except ValueError as err:
                    return self.send_data({"error": str(err)}, 400)
                except KeyError:
                    return self.send_data({"error": "Product not found"}, 404)
                except (RuntimeError, OSError) as err:
                    return self.send_data({"error": str(err)}, 502)
            if url.path != "/market":
                return self.send_data({"error": "Unknown path"}, 404)
            params = parse_qs(url.query)
            store = params.get("store", ["elm"])[0]
            term = params.get("q", [""])[0].strip()
            if store not in {s["id"] for s in market.stores}:
                return self.send_data({"error": "Unknown store"}, 400)
            try:
                if index:
                    index.sync(market.listings())
                    rows = index.search(store)
                    hits = index.search(store, term) if term else rows
                else:
                    rows = [r for r in market.listings() if r["store"] == store]
                    hits = [
                        r
                        for r in rows
                        if all(
                            word
                            in " ".join(
                                (
                                    r["brand"],
                                    r["title"],
                                    r["department"],
                                    r["description"],
                                    *r["ingredients"],
                                )
                            ).lower()
                            for word in term.lower().split()
                        )
                    ]
                published = {
                    r["sku"]: r
                    for r in market.reviews
                    if r["moderation"] == "published"
                }
                for hit in hits:
                    hit["review"] = published.get(hit["sku"])
                self.send_data(
                    {
                        "stores": market.stores,
                        "basket": market.basket(store, rows),
                        "hits": hits,
                        "now": market.now,
                        "step": market.step,
                        "events": [e["label"] for e in market.events],
                        "backend": "SloopDB" if index else "Local reference",
                    }
                )
            except (RuntimeError, OSError) as err:
                self.send_data({"error": str(err)}, 502)

        def do_POST(self):
            with lock:
                return self.handle_event()

        def handle_event(self):
            nonlocal market
            if self.path not in ("/advance", "/restart"):
                return self.send_data({"error": "Unknown path"}, 404)
            if self.headers.get("Content-Type") != "application/json":
                return self.send_data({"error": "Expected JSON"}, 415)
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size < 128:
                    raise ValueError("Invalid request size")
                data = json.loads(self.rfile.read(size))
                if data["step"] != market.step:
                    return self.send_data(
                        {"error": "Refresh before changing the timeline"}, 409
                    )
                if self.path == "/advance":
                    market.advance()
                else:
                    market = Market(path)
                listings = market.listings()
                catalog.sync_listings(listings, market.now)
                if index:
                    index.sync(listings)
                self.send_data({"step": market.step})
            except (ValueError, TypeError, KeyError) as err:
                self.send_data({"error": str(err)}, 400)
            except (RuntimeError, OSError) as err:
                self.send_data({"error": str(err)}, 502)

    print(f"Open http://127.0.0.1:{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Grocery).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--port", type=int, default=8097)
    parser.add_argument("--engine")
    parser.add_argument("--namespace", help="new disposable namespace for this session")
    parser.add_argument(
        "--catalog-release", type=Path, help="generated USDA product release"
    )
    parser.add_argument("--catalog-cache", type=Path, help="reusable SQLite shop index")
    parser.add_argument(
        "--descriptions", type=Path, help="frozen product description JSONL"
    )
    parser.add_argument(
        "--commercial", type=Path, help="weekly commercial feed directory"
    )
    parser.add_argument(
        "--packshots", type=Path, help="exact-GTIN Open Food Facts photo metadata JSONL"
    )
    args = parser.parse_args()
    if bool(args.engine) != bool(args.namespace):
        parser.error("--engine and --namespace must be supplied together")
    serve(
        args.snapshot,
        args.port,
        Index(args.engine, args.namespace) if args.engine else None,
        args.catalog_release,
        args.catalog_cache,
        args.descriptions,
        args.commercial,
        args.packshots,
    )
