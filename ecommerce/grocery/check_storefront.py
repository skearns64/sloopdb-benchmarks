"""Exercise the SloopDB storefront and the inventory timeline on a fresh demo."""

import argparse
import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def verify(base, branded_sku=None, barcode=None):
    def request(path, body=None, **params):
        url = base.rstrip("/") + path
        if params:
            url += "?" + urlencode(params, doseq=True)
        req = Request(
            url,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(req, timeout=12) as response:
            return json.load(response)

    def shop(route, **params):
        return request("/api/shop/" + route, **params)

    assert request("/health")["engine"]["status"] == "ok"
    assert shop("meta")["backend"] == "SloopDB"
    assert shop("suggest", q="avo")["suggestions"]
    assert shop("search", q="avocdao")["corrected_query"] in ("avocado", "avocados")
    browse = shop("search")
    assert browse["total"] >= len(browse["items"]) > 0
    assert (
        sum(row["count"] for row in browse["facets"]["availability"]) == browse["total"]
    )
    filtered = shop(
        "search",
        q="tortilla",
        diet="Gluten-free",
        availability="in_stock",
        sort="price_asc",
    )
    assert filtered["items"]
    assert all(
        "Gluten-free" in row["diet"] and row["available"] > 0
        for row in filtered["items"]
    )
    cents = [row["price_cents"] for row in filtered["items"]]
    assert cents == sorted(cents)
    assert shop("recommend", ids="t01-1,a01-1")["items"]

    if branded_sku and barcode:
        branded = shop("product", id=branded_sku)["product"]
        assert branded["source_url"].startswith("https://fdc.nal.usda.gov/")
        assert branded["description"]
        assert branded["ingredients"]
        assert shop("search", q=barcode)["items"][0]["id"] == branded_sku
        assert (
            shop("search", q="cheese board")["placements"][0]["disclosure"]
            == "Sponsored"
        )

    opening = request("/market", store="elm")
    if opening["step"] != 0:
        raise ValueError("Run against a fresh disposable demo at the opening step")
    assert opening["backend"] == "SloopDB"
    assert opening["basket"]["items"][0]["sku"] == "t01-1"
    assert shop("product", store="elm", id="t01-1")["product"]["available"] == 1

    try:
        assert request("/advance", {"step": 0})["step"] == 1
        assert shop("product", store="elm", id="t01-1")["product"]["available"] == 0
        assert not shop("search", store="elm", q="t01-1", availability="in_stock")[
            "items"
        ]
        assert shop("search", store="lake", q="t01-1", availability="in_stock")["items"]
        replacement = request("/market", store="elm")["basket"]["items"][0]
        assert replacement["sku"] == "t02-1"
        try:
            request("/advance", {"step": 0})
        except HTTPError as error:
            assert error.code == 409
        else:
            raise AssertionError("A stale inventory step was accepted")
    finally:
        assert request("/restart", {"step": 1})["step"] == 0

    assert shop("product", store="elm", id="t01-1")["product"]["available"] == 1
    print(
        "SloopDB storefront, filters, recommendations, stockout, store isolation and rewind passed."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8097")
    parser.add_argument("--branded-sku")
    parser.add_argument("--barcode")
    args = parser.parse_args()
    if bool(args.branded_sku) != bool(args.barcode):
        parser.error("Supply both --branded-sku and --barcode")
    verify(args.url, args.branded_sku, args.barcode)
