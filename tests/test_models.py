"""Offline-тесты нормализации товара Billz (сеть не нужна)."""
import unittest

from app.billz.models import Product

SAMPLE = {
    "id": "p-1",
    "name": "  Футболка Oversize  ",
    "sku": "SKU-100",
    "barcode": "4600000000017",
    "active": True,
    "main_image_url_full": "https://cdn.example/img/1.jpg",
    "shop_prices": [
        {"shop_id": "shopA", "retail_price": 149000, "retail_currency": "сум"},
        {"shop_id": "shopB", "retail_price": 155000, "retail_currency": "сум"},
    ],
    "shop_measurement_values": [
        {"shop_id": "shopA", "active_measurement_value": 3},
        {"shop_id": "shopB", "active_measurement_value": 5},
    ],
}


class TestProductParsing(unittest.TestCase):
    def test_basic_fields(self):
        p = Product.from_billz(SAMPLE, shop_id=None, default_currency="сум")
        self.assertEqual(p.id, "p-1")
        self.assertEqual(p.name, "Футболка Oversize")  # обрезка пробелов
        self.assertEqual(p.sku, "SKU-100")
        self.assertEqual(p.barcode, "4600000000017")
        self.assertEqual(p.image_url, "https://cdn.example/img/1.jpg")
        self.assertTrue(p.active)

    def test_stock_summed_across_shops(self):
        p = Product.from_billz(SAMPLE, shop_id=None, default_currency="сум")
        self.assertEqual(p.stock, 8)
        self.assertTrue(p.in_stock)

    def test_stock_and_price_by_shop(self):
        p = Product.from_billz(SAMPLE, shop_id="shopB", default_currency="сум")
        self.assertEqual(p.stock, 5)
        self.assertEqual(p.price, 155000.0)

    def test_missing_image_falls_back_to_photos_list(self):
        raw = dict(SAMPLE)
        del raw["main_image_url_full"]
        raw["photos"] = [{"photo_url": "https://cdn.example/img/2.jpg"}]
        p = Product.from_billz(raw, shop_id=None, default_currency="сум")
        self.assertEqual(p.image_url, "https://cdn.example/img/2.jpg")

    def test_no_stock(self):
        raw = dict(SAMPLE)
        raw["shop_measurement_values"] = [
            {"shop_id": "shopA", "active_measurement_value": 0}
        ]
        p = Product.from_billz(raw, shop_id=None, default_currency="сум")
        self.assertEqual(p.stock, 0)
        self.assertFalse(p.in_stock)

    def test_flat_quantity_fallback(self):
        raw = {"id": "x", "name": "Товар", "quantity": 7, "price": 1000}
        p = Product.from_billz(raw, shop_id=None, default_currency="сум")
        self.assertEqual(p.stock, 7)
        self.assertEqual(p.price, 1000.0)

    def test_missing_price_is_none(self):
        raw = {"id": "x", "name": "Товар"}
        p = Product.from_billz(raw, shop_id=None, default_currency="сум")
        self.assertIsNone(p.price)


class TestContentHash(unittest.TestCase):
    def test_hash_changes_when_stock_changes(self):
        p1 = Product.from_billz(SAMPLE, shop_id="shopA", default_currency="сум")
        raw2 = dict(SAMPLE)
        raw2["shop_measurement_values"] = [
            {"shop_id": "shopA", "active_measurement_value": 1}
        ]
        p2 = Product.from_billz(raw2, shop_id="shopA", default_currency="сум")
        self.assertNotEqual(p1.content_hash(), p2.content_hash())

    def test_hash_stable_for_same_content(self):
        p1 = Product.from_billz(SAMPLE, shop_id=None, default_currency="сум")
        p2 = Product.from_billz(SAMPLE, shop_id=None, default_currency="сум")
        self.assertEqual(p1.content_hash(), p2.content_hash())


if __name__ == "__main__":
    unittest.main()
