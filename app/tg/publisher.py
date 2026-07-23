"""Публикация и обновление карточек товаров в Telegram-канале.

Инкапсулирует особенности Bot API:
  * товар с фото публикуется как фото-сообщение, без фото — как текст;
  * при смене вида сообщения (появилось/пропало фото) пост пересоздаётся;
  * обрабатывается rate limit (429 → TelegramRetryAfter) с повтором.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import InputMediaPhoto

from app.billz.models import Product
from app.utils.formatting import build_caption

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class PublishResult:
    message_id: int
    has_media: bool


class ChannelPublisher:
    def __init__(self, bot: Bot, channel_id: str) -> None:
        self._bot = bot
        self._channel_id = channel_id

    async def _call(self, coro_factory):
        """Выполнить запрос к Bot API с учётом rate limit (до 5 попыток)."""
        for attempt in range(5):
            try:
                return await coro_factory()
            except TelegramRetryAfter as exc:
                wait = exc.retry_after + 1
                logger.warning("Rate limit, ждём %s c (попытка %s)", wait, attempt + 1)
                await asyncio.sleep(wait)
        # последняя попытка без перехвата — пусть исключение всплывёт
        return await coro_factory()

    # ── создание ───────────────────────────────────────────────────────

    async def create(self, product: Product) -> PublishResult:
        caption = build_caption(product)
        if product.image_url:
            try:
                msg = await self._call(
                    lambda: self._bot.send_photo(
                        self._channel_id,
                        photo=product.image_url,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                    )
                )
                return PublishResult(message_id=msg.message_id, has_media=True)
            except TelegramBadRequest as exc:
                # Telegram не смог скачать картинку по URL — публикуем текстом
                logger.warning(
                    "Не удалось отправить фото товара %s (%s), публикую текстом",
                    product.id,
                    exc,
                )

        msg = await self._call(
            lambda: self._bot.send_message(
                self._channel_id, text=caption, parse_mode=ParseMode.HTML
            )
        )
        return PublishResult(message_id=msg.message_id, has_media=False)

    # ── обновление ─────────────────────────────────────────────────────

    async def update(
        self, product: Product, message_id: int, had_media: bool
    ) -> PublishResult:
        caption = build_caption(product)
        now_media = bool(product.image_url)

        # Вид сообщения изменился (текст↔фото) — редактировать нельзя,
        # пересоздаём пост.
        if now_media != had_media:
            await self.delete(message_id)
            return await self.create(product)

        try:
            if now_media:
                await self._call(
                    lambda: self._bot.edit_message_media(
                        chat_id=self._channel_id,
                        message_id=message_id,
                        media=InputMediaPhoto(
                            media=product.image_url,
                            caption=caption,
                            parse_mode=ParseMode.HTML,
                        ),
                    )
                )
            else:
                await self._call(
                    lambda: self._bot.edit_message_text(
                        chat_id=self._channel_id,
                        message_id=message_id,
                        text=caption,
                        parse_mode=ParseMode.HTML,
                    )
                )
            return PublishResult(message_id=message_id, has_media=now_media)
        except TelegramBadRequest as exc:
            text = str(exc).lower()
            if "message is not modified" in text:
                return PublishResult(message_id=message_id, has_media=now_media)
            if "message to edit not found" in text:
                # пост удалили вручную — создаём заново
                logger.info("Пост товара %s не найден, пересоздаю", product.id)
                return await self.create(product)
            raise

    # ── удаление ───────────────────────────────────────────────────────

    async def delete(self, message_id: int) -> None:
        try:
            await self._call(
                lambda: self._bot.delete_message(self._channel_id, message_id)
            )
        except TelegramBadRequest as exc:
            logger.info("Не удалось удалить сообщение %s: %s", message_id, exc)
