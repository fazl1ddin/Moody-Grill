"""Движок синхронизации: сверяет каталог Billz с уже опубликованными постами
и приводит канал в актуальное состояние.

Алгоритм одного цикла:
  1. Выгрузить все товары из Billz.
  2. Для каждого решить, должен ли он быть опубликован
     (активен и, если ONLY_IN_STOCK, есть остаток).
  3. Нет поста + должен быть → создать (с лимитом новых за цикл).
  4. Есть пост + изменилось содержимое → отредактировать.
  5. Есть пост + больше не должен показываться → по ON_REMOVE:
     пометить «нет в наличии» / удалить / игнорировать.
  6. Товар пропал из каталога вовсе → тоже по ON_REMOVE.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.billz.client import BillzError
from app.billz.models import Product
from app.config import OnRemove

if TYPE_CHECKING:
    from app.billz.client import BillzClient
    from app.config import Settings
    from app.storage.db import StateStore
    from app.tg.publisher import ChannelPublisher

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SyncStats:
    created: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    skipped_new: int = 0  # новые сверх лимита за цикл
    errors: int = 0
    catalog_size: int = 0
    started: bool = True
    error_message: str | None = None
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.error_message:
            return f"❌ Синхронизация не выполнена: {self.error_message}"
        parts = [
            f"каталог: {self.catalog_size}",
            f"создано: {self.created}",
            f"обновлено: {self.updated}",
            f"снято: {self.removed}",
            f"без изменений: {self.unchanged}",
        ]
        if self.skipped_new:
            parts.append(f"отложено новых: {self.skipped_new}")
        if self.errors:
            parts.append(f"ошибок: {self.errors}")
        return "✅ " + ", ".join(parts)


class SyncService:
    def __init__(
        self,
        settings: "Settings",
        billz: "BillzClient",
        publisher: "ChannelPublisher",
        store: "StateStore",
    ) -> None:
        self._s = settings
        self._billz = billz
        self._pub = publisher
        self._store = store
        self._lock = asyncio.Lock()

    @property
    def is_running(self) -> bool:
        return self._lock.locked()

    async def run_once(self) -> SyncStats:
        """Один цикл синхронизации. Защищён локом от параллельного запуска."""
        if self._lock.locked():
            return SyncStats(started=False, error_message="уже выполняется")

        async with self._lock:
            stats = SyncStats()
            try:
                products = await self._billz.fetch_all_products()
            except BillzError as exc:
                logger.error("Billz недоступен: %s", exc)
                stats.error_message = str(exc)
                return stats

            stats.catalog_size = len(products)
            seen_ids: set[str] = set()

            for product in products:
                seen_ids.add(product.id)
                try:
                    await self._sync_product(product, stats)
                except Exception:  # noqa: BLE001 — не роняем весь цикл из-за одного товара
                    logger.exception("Ошибка синхронизации товара %s", product.id)
                    stats.errors += 1

            # товары, которые были опубликованы, но исчезли из каталога
            await self._handle_disappeared(seen_ids, stats)
            logger.info("Цикл синхронизации: %s", stats.summary())
            return stats

    # ── обработка одного товара ────────────────────────────────────────

    async def _sync_product(self, product: Product, stats: SyncStats) -> None:
        should_publish = product.active and (
            not self._s.only_in_stock or product.in_stock
        )
        existing = await self._store.get(product.id)

        if should_publish:
            if existing is None:
                await self._create(product, stats)
            else:
                await self._maybe_update(product, existing, stats)
        else:
            if existing is not None:
                await self._remove(product, existing, stats)
            # если поста и так нет — ничего не делаем

    async def _create(self, product: Product, stats: SyncStats) -> None:
        if stats.created >= self._s.max_new_posts_per_cycle:
            stats.skipped_new += 1
            return
        result = await self._pub.create(product)
        await self._store.upsert(
            product.id,
            result.message_id,
            product.content_hash(),
            product.in_stock,
            result.has_media,
        )
        stats.created += 1
        await self._throttle()

    async def _maybe_update(self, product, existing, stats: SyncStats) -> None:
        if existing.content_hash == product.content_hash():
            stats.unchanged += 1
            return
        result = await self._pub.update(
            product, existing.message_id, existing.has_media
        )
        await self._store.upsert(
            product.id,
            result.message_id,
            product.content_hash(),
            product.in_stock,
            result.has_media,
        )
        stats.updated += 1
        await self._throttle()

    async def _remove(self, product: Product | None, existing, stats: SyncStats) -> None:
        mode = self._s.on_remove
        if mode == OnRemove.IGNORE:
            return
        if mode == OnRemove.DELETE:
            await self._pub.delete(existing.message_id)
            await self._store.delete(existing.product_id)
            stats.removed += 1
            await self._throttle()
            return
        # MARK_UNAVAILABLE — редактируем пост в «нет в наличии».
        if product is None:
            # товар исчез из каталога — данных для карточки нет, просто удаляем
            await self._pub.delete(existing.message_id)
            await self._store.delete(existing.product_id)
            stats.removed += 1
            await self._throttle()
            return

        unavailable = Product(
            id=product.id,
            name=product.name,
            sku=product.sku,
            barcode=product.barcode,
            price=product.price,
            currency=product.currency,
            stock=0,
            image_url=product.image_url,
            active=product.active,
        )
        if existing.content_hash == unavailable.content_hash():
            stats.unchanged += 1
            return
        result = await self._pub.update(
            unavailable, existing.message_id, existing.has_media
        )
        await self._store.upsert(
            product.id,
            result.message_id,
            unavailable.content_hash(),
            False,
            result.has_media,
        )
        stats.removed += 1
        await self._throttle()

    async def _handle_disappeared(self, seen_ids: set[str], stats: SyncStats) -> None:
        known = await self._store.all_ids()
        for product_id in known - seen_ids:
            existing = await self._store.get(product_id)
            if existing is None:
                continue
            try:
                await self._remove(None, existing, stats)
            except Exception:  # noqa: BLE001
                logger.exception("Ошибка снятия исчезнувшего товара %s", product_id)
                stats.errors += 1

    async def _throttle(self) -> None:
        if self._s.send_throttle_seconds > 0:
            await asyncio.sleep(self._s.send_throttle_seconds)
