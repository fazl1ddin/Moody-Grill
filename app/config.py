"""Конфигурация приложения, читается из переменных окружения / .env."""
from __future__ import annotations

from enum import Enum
from functools import cached_property

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class OnRemove(str, Enum):
    """Что делать с постом товара, который пропал из каталога/закончился."""

    MARK_UNAVAILABLE = "mark_unavailable"
    DELETE = "delete"
    IGNORE = "ignore"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram
    telegram_bot_token: str = Field(..., alias="TELEGRAM_BOT_TOKEN")
    telegram_channel_id: str = Field(..., alias="TELEGRAM_CHANNEL_ID")
    # хранится строкой ("1,2,3"); распарсенный список — в свойстве ниже,
    # чтобы pydantic-settings не пытался JSON-декодировать env как список.
    telegram_admin_ids_raw: str = Field("", alias="TELEGRAM_ADMIN_IDS")

    # Billz
    billz_api_url: str = Field("https://api-admin.billz.ai", alias="BILLZ_API_URL")
    billz_secret_token: str = Field(..., alias="BILLZ_SECRET_TOKEN")
    billz_shop_id: str | None = Field(None, alias="BILLZ_SHOP_ID")
    only_in_stock: bool = Field(False, alias="ONLY_IN_STOCK")

    # Синхронизация
    sync_interval_seconds: int = Field(300, alias="SYNC_INTERVAL_SECONDS")
    max_new_posts_per_cycle: int = Field(30, alias="MAX_NEW_POSTS_PER_CYCLE")
    send_throttle_seconds: float = Field(1.0, alias="SEND_THROTTLE_SECONDS")
    on_remove: OnRemove = Field(OnRemove.MARK_UNAVAILABLE, alias="ON_REMOVE")
    default_currency: str = Field("сум", alias="DEFAULT_CURRENCY")

    # Хранилище
    database_path: str = Field("data/state.db", alias="DATABASE_PATH")

    @cached_property
    def telegram_admin_ids(self) -> list[int]:
        raw = self.telegram_admin_ids_raw
        return [int(part.strip()) for part in raw.split(",") if part.strip()]

    @field_validator("billz_api_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("billz_shop_id", mode="before")
    @classmethod
    def _empty_shop_to_none(cls, value: object) -> object:
        if value == "":
            return None
        return value


_settings: Settings | None = None


def get_settings() -> Settings:
    """Ленивая инициализация синглтона настроек."""
    global _settings
    if _settings is None:
        _settings = Settings()  # type: ignore[call-arg]
    return _settings
