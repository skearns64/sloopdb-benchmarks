# Open Food Facts packshots

[packshots.py](packshots.py) builds an optional JSONL overlay for the
USDA-derived retail item master. Each row contains `gtin14`,
`image` (an Open Food Facts front thumbnail) and `source_url`
(the Open Food Facts product page). The storefront can use the product
page for image credit. Attribute photos to **Open Food Facts contributors**
and link to the [CC BY-SA 3.0 license](https://creativecommons.org/licenses/by-sa/3.0/)
where the photographs are shown. The CSV metadata comes from the Open Food Facts
database under ODbL. [Open Food Facts license and attribution guidance](https://openfoodfacts.github.io/documentation/docs/Product-Opener/api/tutorials/license-be-on-the-legal-side/)

The script matches exact GTIN numbers after zero-padding validated UPC/EAN
codes to 14 digits, and requires the image URL's barcode to identify that
same GTIN. It prefers the product export's small front image URL. The export's
`image_small_url` and `image_url` are eligible when the URL names a selected
front thumbnail. Eligible CDN paths name `front` or `front_<language>`,
the photo revision and a 100, 200 or 400 pixel size. A numeric raw upload
filename conveys no front-image selection. Products without a qualifying
photo have no overlay row. An exact barcode match can still show updated
packaging if the USDA label release and the photo are from different dates.
[Official Open Food Facts image URL documentation](https://github.com/openfoodfacts/openfoodfacts-server/blob/main/docs/api/how-to-download-images.md)

## Reproduce

Run from `ecommerce/grocery` with Python 3.10+. The input below is a pinned
version of the official gzip-compressed TSV. The archive is approximately
1.55 GB. Keep it and the generated overlay outside the repository. The join
runs locally with the Python standard library and uses the archive's metadata
without fetching any images.

```sh
curl --fail --location \
  'https://openfoodfacts-ds.s3.eu-west-3.amazonaws.com/en.openfoodfacts.org.products.csv.gz?versionId=1pdH0YWEUFRzrUSOoOgECa0YHpbzEFQf' \
  -o /tmp/daybreak-off-products-1pdH0Y.csv.gz

data_root=/Users/steve/code/sloopdb-benchmarks-data/grocery
python3 generation/packshots.py \
  "$data_root/branded-120k-20250424/retail_item_master.csv" \
  /tmp/daybreak-off-products-1pdH0Y.csv.gz \
  "$data_root/daybreak-packshots.jsonl"
```

The script writes one sorted row per covered GTIN, then reports counts and
SHA-256s for both inputs and the overlay. The OFF archive was last modified
December 1, 2026 at 10:04:25 UTC.

## Recorded coverage

| Check | Result |
|---|---:|
| Distinct USDA GTINs | 120,000 |
| GTINs found in the Open Food Facts export before photo filtering | 102,789 |
| GTINs with a qualifying selected front thumbnail | 34,896 |
| Coverage | 29.08% |

The offline join took 74.99 seconds after download. All output rows had a
unique GTIN from the USDA release and an official image host. Four sampled
thumbnail URLs returned HTTP 200 with JPEG content. Availability was sampled.

| Artifact | SHA-256 |
|---|---|
| USDA `retail_item_master.csv` | `4827fe87727d2e1854788b8ee0bc74a6a1d1186903d3ad9aaa2fd0fc373d83e2` |
| Pinned Open Food Facts gzip export | `7d4ce61258feb904f8da9810350586fcc4c3b58297800e26d6f9f2219cb01f39` |
| `daybreak-packshots.jsonl` | `49c70dfb80d02d4ba7b4aff21e59f2bb2f04d17d7e8c8b8aaeba0aca321386b5` |
