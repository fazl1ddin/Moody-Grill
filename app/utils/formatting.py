"""Формирование текста карточки товара для поста в канале."""
from __future__ import annotations

from html import escape

from app.billz.models import Product


def format_price(price: float | None, currency: str | None) -> str:
    if price is None:
        return "Цена по запросу"
    # 1234567.0 -> "1 234 567"
    whole = int(round(price))
    grouped = f"{whole:,}".replace(",", " ")
    cur = f" {currency}" if currency else ""
    return f"{grouped}{cur}"


def availability_line(product: Product) -> str:
    if product.in_stock:
        return f"✅ В наличии: {product.stock} шт."
    return "❌ Нет в наличии"


def build_caption(product: Product) -> str:
    """HTML-подпись к фото товара. Длина обрезается до лимита Telegram."""
    lines: list[str] = [f"<b>{escape(product.name)}</b>", ""]
    lines.append(f"💰 {escape(format_price(product.price, product.currency))}")
    lines.append(availability_line(product))

    meta: list[str] = []
    if product.sku:
        meta.append(f"Артикул: {escape(product.sku)}")
    if product.barcode:
        meta.append(f"Штрихкод: {escape(product.barcode)}")
    if meta:
        lines.append("")
        lines.append("\n".join(f"<i>{m}</i>" for m in meta))

    caption = "\n".join(lines)
    # Лимит подписи к медиа в Telegram — 1024 символа.
    if len(caption) > 1024:
        caption = caption[:1021] + "…"
    return caption
