"""Команды бота для администраторов: ручной запуск и статус синхронизации."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

if TYPE_CHECKING:
    from app.storage.db import StateStore
    from app.sync.service import SyncService

logger = logging.getLogger(__name__)


def build_router(
    sync_service: "SyncService",
    store: "StateStore",
    admin_ids: list[int],
) -> Router:
    router = Router(name="admin")

    def is_admin(message: Message) -> bool:
        # если админы не заданы — команды доступны всем в личке с ботом
        if not admin_ids:
            return message.chat.type == "private"
        return message.from_user is not None and message.from_user.id in admin_ids

    @router.message(Command("start", "help"))
    async def cmd_start(message: Message) -> None:
        if not is_admin(message):
            return
        await message.answer(
            "🤖 Бот синхронизирует каталог Billz с этим каналом.\n\n"
            "Команды:\n"
            "/sync — запустить синхронизацию сейчас\n"
            "/status — показать статус"
        )

    @router.message(Command("sync"))
    async def cmd_sync(message: Message) -> None:
        if not is_admin(message):
            return
        if sync_service.is_running:
            await message.answer("⏳ Синхронизация уже выполняется…")
            return
        note = await message.answer("⏳ Запускаю синхронизацию…")
        stats = await sync_service.run_once()
        await note.edit_text(stats.summary())

    @router.message(Command("status"))
    async def cmd_status(message: Message) -> None:
        if not is_admin(message):
            return
        posted = await store.count()
        running = "выполняется" if sync_service.is_running else "ожидает"
        await message.answer(
            f"📊 Статус\n"
            f"Опубликовано товаров: {posted}\n"
            f"Синхронизация: {running}"
        )

    @router.message(F.text)
    async def fallback(message: Message) -> None:
        if is_admin(message):
            await message.answer("Не понял команду. /help — список команд.")

    return router
