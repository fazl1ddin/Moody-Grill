"""Нормализованная модель товара Billz.

Ответ Billz API довольно «богатый» и может немного отличаться между
аккаунтами/версиями, поэтому здесь собрана вся логика извлечения нужных
полей в одном месте. Если у вашего аккаунта поля называются иначе —
правьте только `Product.from_billz`, остальной код трогать не нужно.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass


def _first(*values: object) -> object | None:
    """Вернуть первое не-пустое значение."""
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return None


@dataclass(slots=True)
class Product:
    id: str
    name: str
    sku: str | None
    barcode: str | None
    price: float | None
    currency: str | None
    stock: int
    image_url: str | None
    active: bool

    @property
    def in_stock(self) -> bool:
        return self.stock > 0

    @classmethod
    def from_billz(
        cls,
        raw: dict,
        *,
        shop_id: str | None,
        default_currency: str,
    ) -> "Product":
        """Собрать нормализованный товар из сырого объекта Billz.

        shop_id — если задан, цена и остаток берутся по конкретному магазину;
        иначе остаток суммируется по всем магазинам, цена берётся первая.
        """
        product_id = str(_first(raw.get("id"), raw.get("product_id")) or "")
        name = str(_first(raw.get("name"), raw.get("title"), "Без названия"))
        sku = raw.get("sku")
        barcode = _first(raw.get("barcode"), raw.get("barcodes"))
        if isinstance(barcode, list):
            barcode = barcode[0] if barcode else None

        price, currency = cls._extract_price(raw, shop_id, default_currency)
        stock = cls._extract_stock(raw, shop_id)
        image_url = cls._extract_image(raw)
        active = bool(_first(raw.get("active"), raw.get("is_active"), True))

        return cls(
            id=product_id,
            name=name.strip(),
            sku=str(sku).strip() if sku else None,
            barcode=str(barcode).strip() if barcode else None,
            price=price,
            currency=currency,
            stock=stock,
            image_url=image_url,
            active=active,
        )

    # ── извлечение отдельных полей ──────────────────────────────────────

    @staticmethod
    def _extract_price(
        raw: dict, shop_id: str | None, default_currency: str
    ) -> tuple[float | None, str | None]:
        prices = raw.get("shop_prices") or raw.get("prices") or []
        chosen: dict | None = None
        if isinstance(prices, list) and prices:
            if shop_id:
                chosen = next(
                    (p for p in prices if str(p.get("shop_id")) == str(shop_id)), None
                )
            chosen = chosen or prices[0]

        if chosen:
            price = _first(
                chosen.get("retail_price"),
                chosen.get("price"),
                chosen.get("sale_price"),
            )
            currency = _first(
                chosen.get("retail_currency"),
                chosen.get("currency"),
                default_currency,
            )
        else:
            price = _first(raw.get("retail_price"), raw.get("price"))
            currency = _first(raw.get("currency"), default_currency)

        try:
            price_val = float(price) if price is not None else None
        except (TypeError, ValueError):
            price_val = None
        return price_val, str(currency) if currency else None

    @staticmethod
    def _extract_stock(raw: dict, shop_id: str | None) -> int:
        measurements = (
            raw.get("shop_measurement_values")
            or raw.get("measurement_values")
            or raw.get("stocks")
            or []
        )
        if not isinstance(measurements, list) or not measurements:
            # плоское поле остатка, если детализации по магазинам нет
            flat = _first(raw.get("quantity"), raw.get("stock"), 0)
            try:
                return max(0, int(float(flat)))
            except (TypeError, ValueError):
                return 0

        def qty(entry: dict) -> float:
            value = _first(
                entry.get("active_measurement_value"),
                entry.get("measurement_value"),
                entry.get("quantity"),
                entry.get("amount"),
                0,
            )
            try:
                return float(value)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                return 0.0

        if shop_id:
            total = sum(
                qty(m) for m in measurements if str(m.get("shop_id")) == str(shop_id)
            )
        else:
            total = sum(qty(m) for m in measurements)
        return max(0, int(total))

    @staticmethod
    def _extract_image(raw: dict) -> str | None:
        direct = _first(
            raw.get("main_image_url_full"),
            raw.get("main_image_url"),
            raw.get("image_url"),
        )
        if direct:
            return str(direct)

        photos = raw.get("photos") or raw.get("images") or []
        if isinstance(photos, list) and photos:
            first = photos[0]
            if isinstance(first, str):
                return first
            if isinstance(first, dict):
                url = _first(
                    first.get("photo_url"),
                    first.get("url"),
                    first.get("photo"),
                    first.get("image_url"),
                )
                return str(url) if url else None
        return None

    # ── хэш видимого содержимого (для определения изменений) ─────────────

    def content_hash(self) -> str:
        """Хэш полей, которые видит подписчик. Меняется — значит нужно
        отредактировать пост."""
        payload = json.dumps(
            {
                "name": self.name,
                "price": self.price,
                "currency": self.currency,
                "stock": self.stock,
                "image_url": self.image_url,
                "active": self.active,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
