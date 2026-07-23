"""Асинхронный клиент Billz API.

Реализует:
  * авторизацию по secret_token → access_token (с авто-обновлением при 401);
  * постраничную выгрузку товаров с нормализацией в `Product`.

Эндпоинты соответствуют публичному Billz retail API:
  POST {base}/v1/auth/login      {"secret_token": "..."} → {"data": {"access_token": "..."}}
  GET  {base}/v2/products?page=&limit=   → {"products": [...], "count": N}

Если у вашего аккаунта пути/поля отличаются — меняются они только здесь и в
`Product.from_billz`.
"""
from __future__ import annotations

import asyncio
import logging

import httpx

from app.billz.models import Product

logger = logging.getLogger(__name__)


class BillzError(RuntimeError):
    """Ошибка взаимодействия с Billz API."""


class BillzClient:
    def __init__(
        self,
        base_url: str,
        secret_token: str,
        *,
        shop_id: str | None = None,
        default_currency: str = "сум",
        page_size: int = 100,
        timeout: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._secret_token = secret_token
        self._shop_id = shop_id
        self._default_currency = default_currency
        self._page_size = page_size
        self._access_token: str | None = None
        self._auth_lock = asyncio.Lock()
        self._client = httpx.AsyncClient(timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "BillzClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    # ── авторизация ────────────────────────────────────────────────────

    async def _authenticate(self) -> str:
        async with self._auth_lock:
            # мог обновиться другой корутиной, пока ждали лок
            url = f"{self._base_url}/v1/auth/login"
            try:
                resp = await self._client.post(
                    url, json={"secret_token": self._secret_token}
                )
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                raise BillzError(f"Не удалось авторизоваться в Billz: {exc}") from exc

            data = resp.json()
            token = (
                (data.get("data") or {}).get("access_token")
                if isinstance(data.get("data"), dict)
                else None
            ) or data.get("access_token")
            if not token:
                raise BillzError(f"Billz не вернул access_token: {data!r}")
            self._access_token = str(token)
            logger.info("Получен access_token Billz")
            return self._access_token

    async def _auth_header(self) -> dict[str, str]:
        token = self._access_token or await self._authenticate()
        return {"Authorization": f"Bearer {token}"}

    # ── запросы ────────────────────────────────────────────────────────

    async def _get(self, path: str, params: dict) -> dict:
        url = f"{self._base_url}{path}"
        headers = await self._auth_header()
        resp = await self._client.get(url, params=params, headers=headers)

        if resp.status_code == 401:
            # токен протух — обновляем и повторяем один раз
            self._access_token = None
            headers = {"Authorization": f"Bearer {await self._authenticate()}"}
            resp = await self._client.get(url, params=params, headers=headers)

        try:
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise BillzError(f"Ошибка запроса {url}: {exc}") from exc
        return resp.json()

    # ── товары ─────────────────────────────────────────────────────────

    async def iter_products(self):
        """Асинхронный генератор нормализованных товаров (все страницы)."""
        page = 1
        seen = 0
        while True:
            params: dict[str, object] = {"page": page, "limit": self._page_size}
            if self._shop_id:
                params["shop_id"] = self._shop_id

            payload = await self._get("/v2/products", params)
            raw_items, total = _extract_items(payload)
            if not raw_items:
                break

            for raw in raw_items:
                yield Product.from_billz(
                    raw,
                    shop_id=self._shop_id,
                    default_currency=self._default_currency,
                )
            seen += len(raw_items)

            if total is not None and seen >= total:
                break
            if len(raw_items) < self._page_size:
                break
            page += 1

    async def fetch_all_products(self) -> list[Product]:
        return [p async for p in self.iter_products() if p.id]


def _extract_items(payload: dict) -> tuple[list[dict], int | None]:
    """Достать список товаров и общее количество из ответа, устойчиво к
    разным обёрткам ответа."""
    if not isinstance(payload, dict):
        return [], None

    for key in ("products", "data", "items", "results"):
        value = payload.get(key)
        if isinstance(value, list):
            items = value
            break
    else:
        items = []

    total = payload.get("count")
    if total is None:
        total = payload.get("total_count") or payload.get("total")
    try:
        total_int = int(total) if total is not None else None
    except (TypeError, ValueError):
        total_int = None
    return [i for i in items if isinstance(i, dict)], total_int
