"""Offline-тесты движка синхронизации с подставными Billz/Publisher/БД."""
import asyncio
import os
import tempfile
import unittest

from app.billz.models import Product
from app.config import OnRemove
from app.storage.db import StateStore
from app.sync.service import SyncService
from app.tg.publisher import PublishResult


class FakeSettings:
    def __init__(self, **kw):
        self.only_in_stock = kw.get("only_in_stock", False)
        self.max_new_posts_per_cycle = kw.get("max_new_posts_per_cycle", 100)
        self.send_throttle_seconds = 0.0
        self.on_remove = kw.get("on_remove", OnRemove.MARK_UNAVAILABLE)


class FakeBillz:
    def __init__(self, products):
        self.products = products

    async def fetch_all_products(self):
        return list(self.products)


class FakePublisher:
    """Считает вызовы и раздаёт последовательные message_id."""

    def __init__(self):
        self.next_id = 1000
        self.created = []
        self.updated = []
        self.deleted = []

    async def create(self, product):
        self.next_id += 1
        self.created.append(product.id)
        return PublishResult(message_id=self.next_id, has_media=bool(product.image_url))

    async def update(self, product, message_id, had_media):
        self.updated.append((product.id, message_id))
        return PublishResult(message_id=message_id, has_media=bool(product.image_url))

    async def delete(self, message_id):
        self.deleted.append(message_id)


def make_product(pid, stock=5, price=1000, active=True, name="Товар"):
    return Product(
        id=pid,
        name=name,
        sku=None,
        barcode=None,
        price=price,
        currency="сум",
        stock=stock,
        image_url="https://cdn/x.jpg",
        active=active,
    )


class SyncTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.store = StateStore(self.db_path)
        await self.store.connect()
        self.pub = FakePublisher()

    async def asyncTearDown(self):
        await self.store.close()
        os.unlink(self.db_path)

    def make_service(self, products, **settings):
        return SyncService(
            FakeSettings(**settings),  # type: ignore[arg-type]
            FakeBillz(products),  # type: ignore[arg-type]
            self.pub,  # type: ignore[arg-type]
            self.store,
        )


class TestSyncEngine(SyncTestBase):
    async def test_creates_new_products(self):
        svc = self.make_service([make_product("a"), make_product("b")])
        stats = await svc.run_once()
        self.assertEqual(stats.created, 2)
        self.assertEqual(sorted(self.pub.created), ["a", "b"])
        self.assertEqual(await self.store.count(), 2)

    async def test_no_change_second_run(self):
        products = [make_product("a")]
        svc = self.make_service(products)
        await svc.run_once()
        stats = await svc.run_once()
        self.assertEqual(stats.created, 0)
        self.assertEqual(stats.unchanged, 1)
        self.assertEqual(self.pub.updated, [])

    async def test_update_on_stock_change(self):
        products = [make_product("a", stock=5)]
        svc = self.make_service(products)
        await svc.run_once()
        products[0] = make_product("a", stock=2)  # остаток изменился
        svc2 = self.make_service(products)
        stats = await svc2.run_once()
        self.assertEqual(stats.updated, 1)
        self.assertEqual(len(self.pub.updated), 1)

    async def test_max_new_posts_limit(self):
        svc = self.make_service(
            [make_product(str(i)) for i in range(5)], max_new_posts_per_cycle=2
        )
        stats = await svc.run_once()
        self.assertEqual(stats.created, 2)
        self.assertEqual(stats.skipped_new, 3)

    async def test_only_in_stock_skips_zero(self):
        svc = self.make_service(
            [make_product("a", stock=0), make_product("b", stock=3)],
            only_in_stock=True,
        )
        stats = await svc.run_once()
        self.assertEqual(stats.created, 1)
        self.assertEqual(self.pub.created, ["b"])

    async def test_disappeared_product_deleted(self):
        products = [make_product("a"), make_product("b")]
        svc = self.make_service(products, on_remove=OnRemove.DELETE)
        await svc.run_once()
        # "b" исчез из каталога
        svc2 = self.make_service([make_product("a")], on_remove=OnRemove.DELETE)
        stats = await svc2.run_once()
        self.assertEqual(stats.removed, 1)
        self.assertEqual(len(self.pub.deleted), 1)
        self.assertEqual(await self.store.count(), 1)

    async def test_out_of_stock_marked_unavailable(self):
        products = [make_product("a", stock=5)]
        svc = self.make_service(products, only_in_stock=True)
        await svc.run_once()
        # товар закончился
        svc2 = self.make_service(
            [make_product("a", stock=0)], only_in_stock=True,
            on_remove=OnRemove.MARK_UNAVAILABLE,
        )
        stats = await svc2.run_once()
        self.assertEqual(stats.removed, 1)
        # пост отредактирован, а не удалён
        self.assertEqual(len(self.pub.updated), 1)
        self.assertEqual(await self.store.count(), 1)


if __name__ == "__main__":
    unittest.main()
