"""Хранилище состояния синхронизации на SQLite (aiosqlite).

Для каждого товара Billz храним id опубликованного сообщения в канале и хэш
последнего опубликованного содержимого — чтобы понимать, что нужно сделать
на следующем цикле: создать пост, отредактировать или пропустить.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import aiosqlite

_SCHEMA = """
CREATE TABLE IF NOT EXISTS posted_products (
    product_id    TEXT PRIMARY KEY,
    message_id    INTEGER NOT NULL,
    content_hash  TEXT NOT NULL,
    in_stock      INTEGER NOT NULL DEFAULT 1,
    has_media     INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


@dataclass(slots=True)
class PostedProduct:
    product_id: str
    message_id: int
    content_hash: str
    in_stock: bool
    has_media: bool


class StateStore:
    def __init__(self, path: str) -> None:
        self._path = path
        self._db: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        directory = os.path.dirname(self._path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._db = await aiosqlite.connect(self._path)
        self._db.row_factory = aiosqlite.Row
        await self._db.executescript(_SCHEMA)
        await self._db.commit()

    async def close(self) -> None:
        if self._db is not None:
            await self._db.close()
            self._db = None

    @property
    def _conn(self) -> aiosqlite.Connection:
        if self._db is None:
            raise RuntimeError("StateStore не подключён (вызовите connect())")
        return self._db

    async def get(self, product_id: str) -> PostedProduct | None:
        async with self._conn.execute(
            "SELECT product_id, message_id, content_hash, in_stock, has_media "
            "FROM posted_products WHERE product_id = ?",
            (product_id,),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return PostedProduct(
            product_id=row["product_id"],
            message_id=row["message_id"],
            content_hash=row["content_hash"],
            in_stock=bool(row["in_stock"]),
            has_media=bool(row["has_media"]),
        )

    async def all_ids(self) -> set[str]:
        async with self._conn.execute("SELECT product_id FROM posted_products") as cur:
            rows = await cur.fetchall()
        return {row["product_id"] for row in rows}

    async def upsert(
        self,
        product_id: str,
        message_id: int,
        content_hash: str,
        in_stock: bool,
        has_media: bool,
    ) -> None:
        await self._conn.execute(
            """
            INSERT INTO posted_products
                (product_id, message_id, content_hash, in_stock, has_media, updated_at)
            VALUES (?, ?, ?, ?, ?, datetime('now'))
            ON CONFLICT(product_id) DO UPDATE SET
                message_id   = excluded.message_id,
                content_hash = excluded.content_hash,
                in_stock     = excluded.in_stock,
                has_media    = excluded.has_media,
                updated_at   = datetime('now')
            """,
            (product_id, message_id, content_hash, int(in_stock), int(has_media)),
        )
        await self._conn.commit()

    async def delete(self, product_id: str) -> None:
        await self._conn.execute(
            "DELETE FROM posted_products WHERE product_id = ?", (product_id,)
        )
        await self._conn.commit()

    async def count(self) -> int:
        async with self._conn.execute("SELECT COUNT(*) AS c FROM posted_products") as cur:
            row = await cur.fetchone()
        return int(row["c"]) if row else 0
