"""Focused storefront product-detail checks. Run with python3 check_shop_catalog.py."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from grocery import Market, generate
from shop_catalog import ShopCatalog


class ProductDetails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        root = Path(directory.name)
        snapshot, release = root / "market", root / "branded"
        generate(snapshot, 42)
        release.mkdir()
        (release / "retail_item_master.csv").write_text(
            "retailer_item,gtin14,source_fdc_id,display_name,published\n"
            "G-1,1,123,Test milk,2025-01-01\n"
            "G-2,2,124,Test cereal,2025-01-01\n"
            "G-3,3,125,Test water,2025-01-01\n"
        )
        foods = (
            ("123", "1", "MLT", "Milk", "1 cup"),
            ("124", "2", "GRM", "Cereal", ""),
            ("125", "3", "IU", "Water", ""),
        )
        with (release / "supplier_labels.jsonl").open("w") as stream:
            for fdc, gtin, unit, category, household in foods:
                print(
                    json.dumps(
                        {
                            "fdc_id": fdc,
                            "gtin_upc": gtin,
                            "brand_name": "Example",
                            "branded_food_category": category,
                            "ingredients": "",
                            "serving_size": "30",
                            "serving_size_unit": unit,
                            "household_serving_fulltext": household,
                        }
                    ),
                    file=stream,
                )
        (release / "nutrient.csv").write_text(
            "id,name,unit_name\n1008,Energy,KCAL\n1093,Sodium,MG\n"
        )
        (release / "food_nutrient.csv").write_text(
            "fdc_id,nutrient_id,amount\n"
            "123,1093,0\n123,1008,24.75\n"
            "124,1093,17\n124,1008,\n"
            "125,1093,120\n"
        )
        cls.market = Market(snapshot)
        cls.shop = ShopCatalog(snapshot, release, root / "shop.db")

    def test_nutrition_uses_source_units_and_preserves_reported_zero(self):
        milk = self.shop.product({"id": ["G-1"]})["product"]
        self.assertEqual(milk["serving_label"], "1 cup (30 mL)")
        self.assertEqual(milk["nutrition_basis"], "per 100 mL")
        self.assertEqual(
            milk["nutrition"],
            [
                {"name": "Energy", "amount": 24.75, "unit": "kcal"},
                {"name": "Sodium", "amount": 0, "unit": "mg"},
            ],
        )
        self.assertIn("123", milk["source_url"])
        self.assertEqual(milk["reviews"], [])

        cereal = self.shop.product({"id": ["G-2"]})["product"]
        self.assertEqual(cereal["nutrition_basis"], "per 100 g")
        self.assertEqual(
            cereal["nutrition"], [{"name": "Sodium", "amount": 17, "unit": "mg"}]
        )

        water = self.shop.product({"id": ["G-3"]})["product"]
        self.assertNotIn("nutrition_basis", water)
        self.assertEqual(water["nutrition"], [])

    def test_reviews_are_sku_specific_and_fields_are_detail_only(self):
        detail = self.shop.product({"id": ["t01-1"]})
        review = next(row for row in self.market.reviews if row["sku"] == "t01-1")
        self.assertEqual(detail["product"]["reviews"][0]["text"], review["text"])
        self.assertTrue(detail["product"]["reviews"][0]["synthetic"])
        self.assertEqual(self.shop.product({"id": ["t01-2"]})["product"]["reviews"], [])
        cards = (
            self.shop.search({"q": ["Test milk"]})["items"] + detail["recommendations"]
        )
        self.assertTrue(cards)
        for item in cards:
            self.assertTrue({"reviews", "nutrition", "source_url"}.isdisjoint(item))


if __name__ == "__main__":
    unittest.main()
