"""Index store listings and query SloopDB over the public namespace HTTP API."""

import json
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

FIELDS = (
    "store",
    "sku",
    "title",
    "brand",
    "description",
    "department",
    "role",
    "gf_label",
    "unit",
    "quantity",
    "weighted",
    "cents",
    "available",
)


class Index:
    def __init__(self, base, namespace):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", namespace):
            raise ValueError("choose a lowercase namespace name")
        self.url = base.rstrip("/") + "/v1/namespaces/by-name/" + namespace
        self.sent = {}

    def request(self, action, payload, method="POST"):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if key := os.getenv("SEARCHLOOP_API_KEY"):
            headers["Authorization"] = "Bearer " + key
        req = Request(
            self.url + action,
            method=method,
            data=json.dumps(payload).encode(),
            headers=headers,
        )
        try:
            with urlopen(req, timeout=45) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError(
                f"SloopDB HTTP {error.code}: {error.read(2000).decode()}"
            ) from error

    def create(self):
        fields = {key: {"type": "uint32"} for key in ("quantity", "available", "cents")}
        fields["store"] = {"type": "string", "filterable": True}
        self.request("", {"fields": fields}, "PUT")

    def sync(self, rows):
        pending = []
        for r in rows:
            attrs = {key: r[key] for key in FIELDS}
            doc = {
                "id": r["id"],
                "text": " ".join(
                    (
                        r["brand"],
                        r["title"],
                        r["department"],
                        r["description"],
                        " ".join(r["ingredients"]),
                    )
                ),
                "attributes": attrs,
            }
            if self.sent.get(doc["id"]) != doc:
                pending.append(doc)
        for start in range(0, len(pending), 100):
            batch = pending[start : start + 100]
            self.request(":writeDocuments", {"upsert": batch})
            self.sent.update((doc["id"], doc) for doc in batch)

    def search(self, store, term=""):
        request = {
            "rank": {"mode": "match_all"},
            "limit": 100,
            "filters": {"eq": {"field": "store", "value": store}},
            "projection": {"fields": list(FIELDS)},
        }
        if term:
            request["rank"] = {"mode": "text", "query": term}
        result = self.request(":query", request)
        return [hit["fields"] for hit in result["hits"]]
