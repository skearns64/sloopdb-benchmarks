"""Serve Daybreak's storefront and inventory replay from SloopDB."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import RLock
from urllib.parse import parse_qs, urlsplit

from grocery import ROOT
from query_inspector import inspect
from storefront_engine import Sloop, Storefront
from storefront_vectors import Encoder

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
}


def serve(port, engine, embedding_endpoint=None):
    catalog = Storefront(
        engine, Encoder(embedding_endpoint) if embedding_endpoint else None
    )
    lock = RLock()
    routes = {
        "/api/shop/meta": lambda _: catalog.meta(),
        "/api/inspector/meta": lambda _: {
            "namespace": engine.namespace,
            "stores": catalog.meta_data["stores"],
            "default_store": catalog.meta_data["default_store"],
            "semantic": catalog.encoder is not None,
        },
        "/api/shop/search": catalog.search,
        "/api/shop/suggest": catalog.suggest,
        "/api/shop/product": catalog.product,
        "/api/shop/recommend": catalog.recommend,
        "/health": lambda _: {"backend": "SloopDB", "engine": catalog.health()},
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

        def traced(self, function, *args, **kwargs):
            enabled = self.headers.get("X-Daybreak-Inspect") == "1"
            with inspect(enabled) as calls:
                result = function(*args, **kwargs)
            if calls is not None:
                result["inspection"] = calls
            return result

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
            try:
                params = parse_qs(url.query, max_num_fields=100)
                with lock:
                    if url.path == "/market":
                        store = params.get("store", ["elm"])[0]
                        if store not in catalog.stores:
                            return self.send_data({"error": "Unknown store"}, 400)
                        return self.send_data(
                            self.traced(
                                catalog.market,
                                store,
                                params.get("q", [""])[0].strip()[:160],
                            )
                        )
                    if route := routes.get(url.path):
                        return self.send_data(self.traced(route, params))
                return self.send_data({"error": "Unknown path"}, 404)
            except (ValueError, TypeError) as err:
                return self.send_data({"error": str(err)}, 400)
            except KeyError:
                return self.send_data({"error": "Product not found"}, 404)
            except (OSError, RuntimeError) as err:
                self.log_error("%s", err)
                return self.send_data({"error": "SloopDB request failed"}, 502)

        def do_POST(self):
            if self.path == "/api/inspector/query":
                return self.run_query()
            if self.path not in ("/advance", "/restart"):
                return self.send_data({"error": "Unknown path"}, 404)
            if self.headers.get("Content-Type") != "application/json":
                return self.send_data({"error": "Expected JSON"}, 415)
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size < 128:
                    raise ValueError("Invalid request size")
                step = json.loads(self.rfile.read(size))["step"]
                if type(step) is not int:
                    raise ValueError("Expected an integer step")
                enabled = self.headers.get("X-Daybreak-Inspect") == "1"
                with lock, inspect(enabled) as calls:
                    next_step = catalog.advance(step, self.path == "/restart")
                if next_step is None:
                    return self.send_data(
                        {"error": "Refresh before changing the timeline"}, 409
                    )
                return self.send_data(
                    {
                        "step": next_step,
                        **({"inspection": calls} if calls is not None else {}),
                    }
                )
            except (ValueError, TypeError, KeyError) as err:
                return self.send_data({"error": str(err)}, 400)
            except (RuntimeError, OSError) as err:
                self.log_error("%s", err)
                return self.send_data({"error": "SloopDB request failed"}, 502)

        def run_query(self):
            host = self.headers.get("Host")
            if host not in (
                f"localhost:{port}",
                f"127.0.0.1:{port}",
            ) or self.headers.get("Origin") not in (None, f"http://{host}"):
                return self.send_data({"error": "Open the inspector on localhost"}, 403)
            if self.headers.get_content_type() != "application/json":
                return self.send_data({"error": "Expected JSON"}, 415)
            with inspect(True) as calls:
                try:
                    size = int(self.headers.get("Content-Length", 0))
                    if not 0 < size <= 24_576:
                        raise ValueError("Invalid request size")
                    body = json.loads(self.rfile.read(size))
                    result = catalog.inspect_query(body)
                    return self.send_data({"result": result, "inspection": calls})
                except (ValueError, TypeError) as err:
                    return self.send_data({"error": str(err), "inspection": calls}, 400)
                except (RuntimeError, OSError) as err:
                    upstream = calls[-1]["status"] if calls else None
                    code = upstream if upstream and upstream >= 400 else 502
                    return self.send_data(
                        {"error": str(err), "inspection": calls}, code
                    )

    version = f" {catalog.version}" if catalog.version else ""
    print(
        f"Daybreak on http://127.0.0.1:{port} backed by SloopDB{version}",
        flush=True,
    )
    ThreadingHTTPServer(("127.0.0.1", port), Grocery).serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8097)
    parser.add_argument("--engine", required=True)
    parser.add_argument(
        "--namespace", required=True, help="namespace initialized by load_storefront.py"
    )
    parser.add_argument(
        "--embedding-endpoint",
        help="base URL of the Nemotron embedding service used for the catalog",
    )
    args = parser.parse_args()
    serve(args.port, Sloop(args.engine, args.namespace), args.embedding_endpoint)
