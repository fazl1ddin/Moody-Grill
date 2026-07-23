"""Точка входа: поднимает бота (команды админа) и фоновый цикл синхронизации."""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher

from app.billz.client import BillzClient
from app.config import get_settings
from app.storage.db import StateStore
from app.sync.service import SyncService
from app.tg.bot import build_router
from app.tg.publisher import ChannelPublisher

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
logger = logging.getLogger("app")


async def periodic_sync(sync_service: SyncService, interval: int) -> None:
    """Фоновый цикл: запускает синхронизацию каждые `interval` секунд.

    Первый прогон — сразу после старта.
    """
    while True:
        try:
            await sync_service.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — цикл не должен падать
            logger.exception("Непредвиденная ошибка в цикле синхронизации")
        await asyncio.sleep(interval)


async def main() -> None:
    settings = get_settings()

    bot = Bot(token=settings.telegram_bot_token)
    dp = Dispatcher()

    store = StateStore(settings.database_path)
    await store.connect()

    billz = BillzClient(
        base_url=settings.billz_api_url,
        secret_token=settings.billz_secret_token,
        shop_id=settings.billz_shop_id,
        default_currency=settings.default_currency,
    )
    publisher = ChannelPublisher(bot, settings.telegram_channel_id)
    sync_service = SyncService(settings, billz, publisher, store)

    dp.include_router(build_router(sync_service, store, settings.telegram_admin_ids))

    sync_task = asyncio.create_task(
        periodic_sync(sync_service, settings.sync_interval_seconds)
    )

    logger.info(
        "Старт: канал=%s, интервал=%s c, only_in_stock=%s",
        settings.telegram_channel_id,
        settings.sync_interval_seconds,
        settings.only_in_stock,
    )
    try:
        await dp.start_polling(bot)
    finally:
        sync_task.cancel()
        try:
            await sync_task
        except asyncio.CancelledError:
            pass
        await billz.aclose()
        await store.close()
        await bot.session.close()
        logger.info("Остановлено")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
