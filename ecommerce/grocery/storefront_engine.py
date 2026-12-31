"""Daybreak's shopping read and write paths over SloopDB's public API."""

import json
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from datetime import datetime
from difflib import get_close_matches
from time import perf_counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from catalog_fields import (
    CAMPAIGN_STORES,
    COMPLEMENTS,
    DIETS,
    PAGE_SIZE,
    SYNONYM_GROUPS,
    TOKEN,
    bounded_int,
    param,
    product_title,
    query_terms,
    selected,
)
from grocery import choose_basket
from query_inspector import record
from storefront_vectors import DIMENSION, MODEL_SPEC, VECTOR_FIELD, VECTOR_WINDOW

ATTRS = {
    **dict.fromkeys(
        (
            "kind",
            "store",
            "sku",
            "family",
            "gtin",
            "title",
            "title_key",
            "brand",
            "department",
            "category",
            "diet_code",
            "availability",
            "offer_id",
            "role",
            "gf_label",
            "unit",
            "search_body",
        ),
        "string",
    ),
    **dict.fromkeys(
        (
            "available",
            "basket_available",
            "list_cents",
            "price_cents",
            "priority",
            "quantity",
        ),
        "uint32",
    ),
    "sale": "bool",
    "weighted": "bool",
    "payload": "json",
}
CARD = (
    "sku",
    "title",
    "brand",
    "department",
    "category",
    "payload",
    "available",
    "list_cents",
    "price_cents",
    "diet_code",
    "weighted",
    "sale",
    "family",
)
OPS = (
    "store",
    "sku",
    "title",
    "brand",
    "department",
    "role",
    "gf_label",
    "unit",
    "quantity",
    "weighted",
    "price_cents",
    "basket_available",
)
FACETS = {
    "department": 20,
    "category": 300,
    "brand": 50,
    "diet_code": 16,
    "availability": 2,
}
TEXT_FIELDS = ("title", "search_body")
ANALYZER = {
    "tokenizer": "alyze_word_v4",
    "language": "english",
    "stemming": True,
    "remove_stopwords": False,
    "ascii_folding": True,
    "case_sensitive": False,
}


def compare(operator, field, value):
    return {
        operator: {
            "field": field,
            "values" if operator in ("in", "not_in") else "value": value,
        }
    }


def eq(field, value):
    return compare("eq", field, value)


def doc(identity, attributes):
    return {"id": identity, "attributes": attributes}


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def unpack(row):
    return row["payload"]


def fields(response):
    return [hit["fields"] for hit in response["hits"]]


def card(row):
    return {
        **unpack(row),
        **{
            key: row[key]
            for key in (
                "title",
                "brand",
                "department",
                "category",
                "available",
                "list_cents",
                "price_cents",
                "weighted",
                "sale",
            )
        },
        "id": row["sku"],
        "diet": [
            name for bit, name in enumerate(DIETS) if int(row["diet_code"]) & (1 << bit)
        ],
    }


class Sloop:
    def __init__(self, address, namespace):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", namespace):
            raise ValueError("Choose a lowercase SloopDB namespace")
        self.base = address.rstrip("/")
        self.namespace = namespace
        self.url = f"{self.base}/v1/{namespace}"
        self.key = os.getenv("SEARCHLOOP_API_KEY")

    def call(self, action="", body=None, method="POST", *, base=None, markdown=False):
        headers = {"Accept": "text/markdown" if markdown else "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        request = Request(
            (base or self.url) + action,
            method=method,
            data=packed(body).encode() if body is not None else None,
            headers=headers,
        )
        started = perf_counter()
        try:
            with urlopen(request, timeout=25) as response:
                result = (
                    response.read().decode("utf-8") if markdown else json.load(response)
                )
                record(method, request.full_url, body, result, started, response.status)
                return result
        except HTTPError as error:
            reason = error.read(1000).decode(errors="replace")
            record(method, request.full_url, body, reason, started, error.code)
            raise RuntimeError(f"SloopDB HTTP {error.code}: {reason}") from error
        except OSError as error:
            record(method, request.full_url, body, str(error), started, None)
            raise

    def create(self, vectors=False):
        schema = {
            key: {"type": kind, "filterable": True} for key, kind in ATTRS.items()
        }
        for key in TEXT_FIELDS:
            schema[key]["full_text_search"] = ANALYZER
        if vectors:
            schema[VECTOR_FIELD] = {
                "type": "vector",
                "vector": {"dim": DIMENSION, "metric": "cosine"},
            }
        return self.call("", {"fields": schema}, "PUT")

    def write(self, operation, rows):
        return self.call(":writeDocuments", {operation: rows, "durability": "durable"})

    def query(
        self,
        filters,
        projection=(),
        limit=24,
        *,
        rank=None,
        sort=(),
        facets=None,
        window=None,
    ):
        request = {
            "filters": {"all": filters},
            "projection": {"fields": list(projection)},
            "limit": limit,
            "rank": rank or {"mode": "match_all"},
        }
        if window is not None:
            request["window"] = window
        if sort:
            request["sort"] = [
                {"field": key, "dir": direction} for key, direction in sort
            ]
        if facets:
            request["aggregations"] = {
                "terms": [
                    {"field": field, "limit": limit} for field, limit in facets.items()
                ]
            }
        return self.call(":query", request)

    def version(self):
        # A managed endpoint may expose only /v1 routes.
        try:
            return self.call("/health", method="GET", base=self.base).get("version")
        except RuntimeError as error:
            if isinstance(error.__cause__, HTTPError) and error.__cause__.code == 404:
                return None
            raise

    def controls(self, identities):
        if not identities:
            return {}
        rows = fields(
            self.query(
                [eq("store", "_control"), compare("in", "sku", identities)],
                ["sku", "payload"],
                len(identities),
            )
        )
        return {row["sku"]: unpack(row) for row in rows}

    def by_id(self, identity):
        return self.controls([identity])[identity]


def text_filter(tokens):
    terms = " ".join(tokens)
    parts = []
    for aliases in SYNONYM_GROUPS:
        for alias in aliases:
            words = alias.split()
            for start in range(len(tokens)):
                end = start + len(words)
                if tokens[start:end] == words:
                    parts.append(
                        {
                            "any": [
                                {
                                    "text": {
                                        "fields": list(TEXT_FIELDS),
                                        "query": choice,
                                        "operator": "and",
                                    }
                                }
                                for choice in aliases
                            ]
                        }
                    )
                    terms = " ".join(tokens[:start] + tokens[end:])
                    if terms:
                        parts.append(
                            {
                                "text": {
                                    "fields": list(TEXT_FIELDS),
                                    "query": terms,
                                    "operator": "and",
                                }
                            }
                        )
                    return parts
    return (
        [{"text": {"fields": list(TEXT_FIELDS), "query": terms, "operator": "and"}}]
        if terms
        else []
    )


def rank_text(text, *, fuzzy=False):
    return {
        "mode": "text",
        "query": text,
        "fields": [
            {"field": "title", "weight": 5.0},
            {"field": "search_body", "weight": 1.0},
        ],
        "combine": "bm25_f",
        **({"fuzzy": {"max_edits": 1}} if fuzzy else {}),
    }


def buckets(response, name):
    return (
        response.get("aggregations", {})
        .get("terms", {})
        .get(name, {})
        .get("buckets", [])
    )


def within(clock, start, end):
    return datetime.fromisoformat(start) <= clock < datetime.fromisoformat(end)


def keyword(tokens, rule):
    needle = TOKEN.findall(rule["phrase"].casefold())
    if not needle:
        return False
    if rule["match"] == "exact":
        return tokens == needle or tokens == TOKEN.findall(
            product_title(rule["phrase"]).casefold()
        )
    return any(
        tokens[i : i + len(needle)] == needle
        for i in range(len(tokens) - len(needle) + 1)
    )


class Storefront:
    def __init__(self, engine, encoder=None):
        self.engine = engine
        self.config = engine.by_id("_settings")
        self.encoder = encoder
        vector_settings = self.config.get("vectors", {})
        if encoder is not None and any(
            vector_settings.get(key) != value for key, value in MODEL_SPEC.items()
        ):
            raise ValueError("The query model does not match the catalog vectors")
        self.meta_data = self.config["meta"]
        self.stores = {row["id"] for row in self.meta_data["stores"]}
        self.version = engine.version()

    def health(self):
        # Read the same catalog that serves this storefront, even after startup.
        self.engine.by_id("_settings")
        return {"status": "ok", "version": self.version}

    def state(self):
        return self.engine.by_id("_timeline")

    def meta(self):
        return {
            **self.meta_data,
            "backend": "SloopDB",
            "engine_version": self.version,
            "search_modes": ["keyword", "vector"] if self.encoder else ["keyword"],
            **({"embedding_model": MODEL_SPEC} if self.encoder else {}),
        }

    def store(self, params):
        preferred = param(params, "store")
        return (
            preferred if preferred in self.stores else self.meta_data["default_store"]
        )

    @staticmethod
    def filter_dimensions(params):
        dimensions = {}
        for name in ("department", "category", "brand", "availability"):
            values = selected(params, name)
            if values:
                dimensions[name] = compare("in", name, values)
        if claims := selected(params, "diet"):
            mask = sum(
                1 << bit
                for bit, name in enumerate(DIETS)
                if name.casefold() in {v.casefold() for v in claims}
            )
            dimensions["diet_code"] = compare(
                "in",
                "diet_code",
                [str(bits) for bits in range(16) if bits & mask] or ["-"],
            )
        return dimensions

    def filter_base(self, params, store):
        result = [eq("store", store)]
        if param(params, "sale") == "1":
            result.append(eq("sale", True))
        if value := param(params, "max_price"):
            result.append(
                compare(
                    "lte", "price_cents", bounded_int(value, 2**31 - 1, 0, 2**31 - 1)
                )
            )
        return result

    def correct(self, store, tokens):
        if len(tokens) != 1 or len(tokens[0]) < 4:
            return None
        response = self.engine.query(
            [eq("store", store)],
            ["title"],
            12,
            rank=rank_text(tokens[0], fuzzy=True),
        )
        words = {word for row in fields(response) for word in query_terms(row["title"])}
        closest = get_close_matches(tokens[0], sorted(words), n=1, cutoff=0.7)
        return closest[0] if closest else None

    def search(self, params):
        store = self.store(params)
        term = param(params, "q").strip()[:160]
        tokens = query_terms(term)
        page = bounded_int(param(params, "page"), 1, 1, 100000)
        base = self.filter_base(params, store)
        dimensions = self.filter_dimensions(params)
        sort = self.sort(params)
        exact_id = term.removeprefix("G-")
        barcode = (
            exact_id.isascii()
            and exact_id.isdigit()
            and len(exact_id) in (8, 12, 13, 14)
        )
        pilot_id = bool(re.fullmatch(r"[a-z]\d{2}-\d+", term))
        if tokens and not (barcode or pilot_id) and param(params, "mode") == "vector":
            return self.vector_search(params, term, store, base, dimensions, sort, page)
        tie_break = (("title_key", "asc"), ("sku", "asc"))

        def query_page(words, page):
            if barcode:
                population = [*base, eq("gtin", exact_id.zfill(14))]
                rank = None
            elif pilot_id:
                population = [*base, eq("sku", term)]
                rank = None
            else:
                population = [*base, *text_filter(words)]
                rank = rank_text(" ".join(words)) if words and sort is None else None
                # Rank with expansion terms too, so an alias may supply the entire match.
                if rank and any("any" in value for value in population):
                    rank["query"] = " ".join(
                        [
                            *words,
                            *(
                                x["text"]["query"]
                                for value in population
                                for x in value.get("any", [])
                            ),
                        ]
                    )
            order = (
                (
                    (*sort, *tie_break)
                    if sort
                    else (("priority", "asc"), ("available", "desc"), *tie_break)
                )
                if rank is None
                else ()
            )
            response = self.engine.query(
                [*population, *dimensions.values()],
                CARD,
                page * PAGE_SIZE,
                rank=rank,
                sort=order,
                facets={
                    "kind": 2,
                    **{k: v for k, v in FACETS.items() if k not in dimensions},
                },
            )
            total = sum(row["count"] for row in buckets(response, "kind"))
            return population, response, total

        corrected = None
        population, result, total = query_page(tokens, page)
        if total == 0 and not dimensions:
            corrected = self.correct(store, tokens)
            if corrected:
                population, result, total = query_page([corrected], page)
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        if page > pages:
            page = pages
            population, result, total = query_page(
                [corrected] if corrected else tokens, page
            )
        facets = self.facets(params, population, dimensions, result)
        return {
            "items": [card(row) for row in fields(result)[(page - 1) * PAGE_SIZE :]],
            "total": total,
            "page": page,
            "pages": pages,
            "facets": facets,
            "placements": self.placements(params, store, term) if page == 1 else [],
            **({"corrected_query": corrected} if corrected else {}),
        }

    @staticmethod
    def sort(params):
        return {
            "price_asc": (("price_cents", "asc"),),
            "price_desc": (("price_cents", "desc"),),
            "name": (("title_key", "asc"),),
        }.get(param(params, "sort"))

    def vector_rank(self, term):
        if self.encoder is None:
            raise ValueError(
                "Semantic search requires the model used to embed this catalog"
            )
        return {
            "mode": "vector",
            "field": VECTOR_FIELD,
            "engine": "exact",
            "vector": self.encoder.query(term),
        }

    def inspect_query(self, request):
        if not isinstance(request, dict):
            raise TypeError("Expected a query object")
        mode = request.get("mode")
        text = request.get("text")
        if not isinstance(text, str) or not text.strip() or len(text.encode()) > 8192:
            raise ValueError("Enter a query of up to 8 KiB")
        text = text.strip()
        if mode == "slq":
            return self.engine.call(":slq", {"slq": text, "query_timeout_ms": 8000})
        if mode not in ("keyword", "semantic", "agentic"):
            raise ValueError("Choose a query mode")
        store = request.get("store")
        if not isinstance(store, str) or store not in self.stores:
            raise ValueError("Choose a Daybreak store")
        limit = request.get("limit")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Choose a row limit between 1 and 50")
        filters = [eq("store", store)]
        if mode == "agentic":
            markdown = request.get("format") == "markdown"
            return self.engine.call(
                "/v1/agent/search",
                {
                    "scope": [self.engine.namespace],
                    "query": text,
                    "effort": "medium",
                    "filters": {"all": filters},
                    "limit": limit,
                    "format": "markdown" if markdown else "json",
                    "include_queries": True,
                    "include_anchors": False,
                },
                base=self.engine.base,
                markdown=markdown,
            )
        rank = self.vector_rank(text) if mode == "semantic" else rank_text(text)
        return self.engine.query(
            filters,
            (
                "sku",
                "title",
                "brand",
                "department",
                "category",
                "price_cents",
                "availability",
            ),
            limit,
            rank=rank,
        )

    def vector_search(self, params, term, store, base, dimensions, sort, page):
        ranking = self.vector_rank(term)

        def candidates(population, projection, order=()):
            result = self.engine.query(
                population,
                projection,
                VECTOR_WINDOW,
                rank=ranking,
                sort=order,
                window=VECTOR_WINDOW if order else None,
            )
            return fields(result)

        def scope(rows):
            ids = [row["sku"] for row in rows]
            return [eq("store", store), compare("in", "sku", ids)] if ids else None

        order = (*sort, ("sku", "asc")) if sort else ()
        found = candidates([*base, *dimensions.values()], CARD, order)
        selected_scope = scope(found)
        aggregations = (
            self.engine.query(
                selected_scope,
                limit=0,
                facets={
                    name: cap for name, cap in FACETS.items() if name not in dimensions
                },
            )
            if selected_scope
            else {}
        )
        facets = self.facets(
            params,
            base,
            dimensions,
            aggregations,
            vector_scope=lambda population: scope(candidates(population, ["sku"])),
        )
        pages = max(1, (len(found) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, pages)
        offset = (page - 1) * PAGE_SIZE
        return {
            "items": [card(row) for row in found[offset : offset + PAGE_SIZE]],
            "total": len(found),
            "page": page,
            "pages": pages,
            "facets": facets,
            "placements": self.placements(params, store, term) if page == 1 else [],
            "search_mode": "vector",
            "vector_limit": VECTOR_WINDOW,
        }

    def facets(self, params, population, dimensions, result, vector_scope=None):
        def calc(name):
            subset = [*population, *(v for k, v in dimensions.items() if k != name)]
            if vector_scope is not None:
                subset = vector_scope(subset)
                if subset is None:
                    return name, []
            response = self.engine.query(subset, limit=0, facets={name: FACETS[name]})
            values = buckets(response, name)
            if name == "brand":
                captured = {row["value"] for row in values}
                missing = [
                    value for value in selected(params, name) if value not in captured
                ]
                if missing:
                    selected_counts = self.engine.query(
                        [*subset, compare("in", name, missing)],
                        limit=0,
                        facets={name: len(missing)},
                    )
                    values.extend(buckets(selected_counts, name))
            return name, values

        counts = {name: buckets(result, name) for name in FACETS}
        if dimensions:
            with ThreadPoolExecutor(max_workers=len(dimensions)) as executor:
                jobs = [
                    executor.submit(copy_context().run, calc, name)
                    for name in dimensions
                ]
                counts.update(job.result() for job in jobs)
        diet = Counter()
        for row in counts.pop("diet_code"):
            for bit, value in enumerate(DIETS):
                if int(row["value"]) & (1 << bit):
                    diet[value] += row["count"]
        counts["diet"] = [
            {"value": value, "count": count} for value, count in diet.items()
        ]
        for name, entries in counts.items():
            entries[:] = [row for row in entries if row["value"]]
            options = selected(params, name)
            present = {str(row["value"]).casefold() for row in entries}
            entries.extend(
                {"value": value, "count": 0}
                for value in options
                if value.casefold() not in present
            )
            chosen = {value.casefold() for value in options}
            entries.sort(
                key=lambda row: (
                    str(row["value"]).casefold() not in chosen,
                    -row["count"],
                    str(row["value"]).casefold(),
                )
            )
            if name == "brand":
                del entries[FACETS[name] :]
        return counts

    def suggest(self, params):
        tokens = query_terms(param(params, "q"))
        if not tokens or len(" ".join(tokens)) < 2:
            return {"suggestions": []}
        store = self.store(params)
        needle = " ".join(tokens)
        rows = fields(
            self.engine.query(
                [
                    eq("store", store),
                    {
                        "any": [
                            compare("prefix", "title_key", needle),
                            compare("contains", "title_key", " " + needle),
                        ]
                    },
                ],
                ["title"],
                24,
                sort=(("priority", "asc"), ("title_key", "asc")),
            )
        )
        suggestions = list(dict.fromkeys(row["title"] for row in rows))
        if not suggestions and (corrected := self.correct(store, tokens)):
            suggestions.append(corrected)
        return {"suggestions": suggestions[:8]}

    def listings(self, store, ids, extra=()):
        return (
            fields(
                self.engine.query(
                    [eq("store", store), compare("in", "sku", ids), *extra],
                    (*CARD, "offer_id"),
                    len(ids),
                )
            )
            if ids
            else []
        )

    def product(self, params):
        identity = param(params, "id")
        store = self.store(params)
        rows = self.listings(store, [identity])
        if not rows:
            return {"product": None, "recommendations": []}
        details = self.engine.by_id("product-" + identity)
        return {
            "product": {**card(rows[0]), **details},
            "recommendations": self.related(store, rows),
        }

    def recommend(self, params):
        store = self.store(params)
        ids = list(dict.fromkeys(filter(None, param(params, "ids").split(","))))[:12]
        return {"items": self.related(store, self.listings(store, ids))}

    def related(self, store, rows):
        if not rows:
            return []
        excluded = {row["family"] for row in rows}
        categories = list(dict.fromkeys(row["category"] for row in rows))
        complements = [
            target for name in categories for target in COMPLEMENTS.get(name, ())
        ]
        buckets_by = {
            "category": complements + categories
            if len(rows) > 1
            else categories + complements,
            "department": [row["department"] for row in rows],
        }
        out = []
        for name, values in buckets_by.items():
            for value in dict.fromkeys(values):
                response = self.engine.query(
                    [
                        eq("store", store),
                        eq(name, value),
                        compare("gt", "available", 0),
                        compare("not_in", "family", sorted(excluded)),
                    ],
                    CARD,
                    1,
                    sort=(("priority", "asc"), ("title_key", "asc")),
                )
                if entries := fields(response):
                    row = entries[0]
                    out.append(card(row))
                    excluded.add(row["family"])
                if len(out) >= 8:
                    return out
        if len(out) < 8:
            response = self.engine.query(
                [
                    eq("store", store),
                    compare("gt", "available", 0),
                    compare("lt", "priority", 8),
                    compare("not_in", "family", sorted(excluded)),
                ],
                CARD,
                8 - len(out),
                sort=(("priority", "asc"), ("title_key", "asc")),
            )
            for row in fields(response):
                if row["family"] not in excluded:
                    out.append(card(row))
                    excluded.add(row["family"])
        return out

    def placements(self, params, store, term):
        bookings = self.config["bookings"]
        if not bookings or any(
            param(params, key, "pickup") != "pickup"
            for key in ("fulfillment", "channel")
        ):
            return []
        tokens = TOKEN.findall(term.casefold())
        categories = selected(params, "category")
        if not tokens and not categories:
            return []
        clock = datetime.fromisoformat(self.state()["now"])
        eligible = []
        for booking in bookings:
            product = booking["product_placement"]
            if not (
                booking["state"] == "approved"
                and booking["purpose"] == "weekly_feature"
                and booking["kind"] in ("sponsored", "retailer_feature")
                and "pickup" in booking["fulfillment"]
                and store
                in [CAMPAIGN_STORES.get(code) for code in booking["store_codes"]]
                and within(clock, booking["starts"], booking["ends"])
                and within(clock, product["feature_from"], product["feature_until"])
                and product["featured_sku"] == booking["item"]
            ):
                continue
            if tokens:
                search = booking["search"]
                if not (
                    search["placement"] == "web.search.grid"
                    and any(keyword(tokens, rule) for rule in search["positive"])
                    and not any(keyword(tokens, rule) for rule in search["negative"])
                ):
                    continue
            elif not (
                booking["browse"]["placement"] == "web.category.carousel"
                and booking["browse"]["category"] == booking["category"]
                and self.config["circular_categories"].get(booking["flight"])
                in categories
            ):
                continue
            eligible.append(booking)
        filters = self.filter_base(params, store)[1:] + list(
            self.filter_dimensions(params).values()
        )
        candidates = {
            row["sku"]: row
            for row in self.listings(
                store,
                sorted({row["item"] for row in eligible}),
                [*filters, compare("gt", "available", 0)],
            )
        }
        out = []
        for booking in eligible:
            row = candidates.get(booking["item"])
            deal = booking["product_placement"]["required_deal"]
            if row and (not deal or row.get("offer_id") == deal):
                candidates.pop(booking["item"])
                out.append(
                    {
                        **card(row),
                        "disclosure": "Sponsored"
                        if booking["kind"] == "sponsored"
                        else "Featured",
                    }
                )
                if len(out) == 3:
                    break
        return out

    def market(self, store, term):
        state = self.state()
        predicates = [eq("store", store), eq("kind", "pilot")]
        rows = fields(self.engine.query(predicates, OPS, 200))
        hits = (
            fields(
                self.engine.query(
                    [*predicates, *text_filter(query_terms(term))],
                    OPS,
                    200,
                    rank=rank_text(term),
                )
            )
            if term
            else rows
        )

        def ops_row(row):
            return {
                **row,
                "available": row["basket_available"],
                "cents": row["price_cents"],
            }

        product_details = self.engine.controls(
            ["product-" + row["sku"] for row in hits]
        )
        decorated = []
        for row in hits:
            details = product_details["product-" + row["sku"]]
            decorated.append(
                {
                    **ops_row(row),
                    "description": details["description"],
                    "review": next(iter(details["reviews"]), None),
                }
            )
        return {
            "stores": self.config["ops_stores"],
            "now": state["local_now"],
            "step": state["step"],
            "events": self.config["events"],
            "backend": "SloopDB",
            "hits": decorated,
            "basket": choose_basket(
                store,
                [ops_row(row) for row in rows],
                self.config["slots"],
                state["local_now"],
            ),
        }

    def advance(self, step, restart=False):
        state = self.state()
        if state["step"] != step:
            return None
        next_step = 0 if restart else min(step + 1, len(self.config["events"]))
        if next_step == step:
            return step
        action = self.engine.by_id(f"_step-{next_step}")
        state_record = {k: v for k, v in action.items() if k != "patches"}
        self.engine.write(
            "patch",
            [
                *action["patches"],
                doc("_timeline", {"payload": state_record}),
            ],
        )
        return next_step
