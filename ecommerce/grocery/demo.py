"""Serve the Market Street reference or SloopDB-backed grocery demo on loopback."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from engine import Index
from grocery import ROOT, Market


def serve(path, port, index):
    market = Market(path)
    if index:
        index.create()
        index.sync(market.listings())

    class Grocery(BaseHTTPRequestHandler):
        def send_data(self, value, code=200):
            html = isinstance(value, bytes)
            payload = value if html else json.dumps(value).encode()
            self.send_response(code)
            self.send_header(
                "Content-Type",
                "text/html; charset=utf-8" if html else "application/json",
            )
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/":
                return self.send_data((ROOT / "index.html").read_bytes())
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
                if index:
                    index.sync(market.listings())
                self.send_data({"step": market.step})
            except (ValueError, TypeError, KeyError) as err:
                self.send_data({"error": str(err)}, 400)
            except (RuntimeError, OSError) as err:
                self.send_data({"error": str(err)}, 502)

    print(f"Open http://127.0.0.1:{port}", flush=True)
    HTTPServer(("127.0.0.1", port), Grocery).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--port", type=int, default=8097)
    parser.add_argument("--engine")
    parser.add_argument("--namespace", help="new disposable namespace for this session")
    args = parser.parse_args()
    if bool(args.engine) != bool(args.namespace):
        parser.error("--engine and --namespace must be supplied together")
    serve(
        args.snapshot,
        args.port,
        Index(args.engine, args.namespace) if args.engine else None,
    )
