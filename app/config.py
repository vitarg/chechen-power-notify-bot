from __future__ import annotations

from functools import lru_cache
from zoneinfo import ZoneInfo

from pydantic import Field, HttpUrl, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: str = Field(alias="BOT_TOKEN")
    telegram_proxy_url: str | None = Field(default=None, alias="TELEGRAM_PROXY_URL")
    telegram_relay_url: str | None = Field(default=None, alias="TELEGRAM_RELAY_URL")
    telegram_relay_key: SecretStr | None = Field(default=None, alias="TELEGRAM_RELAY_KEY")
    database_url: str = Field(alias="DATABASE_URL")
    admin_ids: list[int] = Field(default_factory=list, alias="ADMIN_IDS")
    source_api_url: str = Field(
        default="https://chechenenergo.ru/wp-json/tribe/events/v1/events",
        alias="SOURCE_API_URL",
    )
    source_calendar_url: str = Field(
        default="https://chechenenergo.ru/events/mesyacz/",
        alias="SOURCE_CALENDAR_URL",
    )
    timezone: str = Field(default="Europe/Moscow", alias="TIMEZONE")
    lookahead_days: int = Field(default=30, alias="LOOKAHEAD_DAYS")
    error_alert_threshold: int = Field(default=3, alias="ERROR_ALERT_THRESHOLD")
    delivery_enabled: bool = Field(default=True, alias="DELIVERY_ENABLED")
    legacy_address_matching_enabled: bool = Field(default=False, alias="LEGACY_ADDRESS_MATCHING_ENABLED")
    miniapp_url: str | None = Field(default=None, alias="MINIAPP_URL")
    miniapp_host: str = Field(default="127.0.0.1", alias="MINIAPP_HOST")
    miniapp_port: int = Field(default=8080, ge=1, le=65535, alias="MINIAPP_PORT")
    admin_token: str | None = Field(default=None, alias="ADMIN_TOKEN")
    channel_id: str | None = Field(default=None, alias="CHANNEL_ID")
    backup_telegram_channel: str | None = Field(default=None, alias="BACKUP_TELEGRAM_CHANNEL")
    admin_log_chat_id: int | None = Field(default=None, alias="ADMIN_LOG_CHAT_ID")
    admin_notify_events: bool = Field(default=True, alias="ADMIN_NOTIFY_EVENTS")

    @field_validator("admin_token", "channel_id", "backup_telegram_channel", mode="before")
    @classmethod
    def parse_optional_str(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("admin_log_chat_id", mode="before")
    @classmethod
    def parse_optional_int(cls, value: object) -> int | None:
        if value is None or str(value).strip() == "":
            return None
        return int(str(value).strip())

    @field_validator("telegram_relay_url", mode="before")
    @classmethod
    def parse_telegram_relay_url(cls, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        url = HttpUrl(value.strip())
        if url.scheme != "https" or url.username or url.password or url.path != "/" or url.query or url.fragment:
            raise ValueError("TELEGRAM_RELAY_URL must be an HTTPS origin")
        return str(url).rstrip("/")

    @field_validator("miniapp_url", mode="before")
    @classmethod
    def parse_miniapp_url(cls, value: str | None) -> str | None:
        if not value or not value.strip():
            return None
        url = HttpUrl(value)
        if url.scheme != "https" or url.username or url.password:
            raise ValueError("MINIAPP_URL must be a public HTTPS URL without credentials")
        return str(url)

    @field_validator("admin_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: object) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, list):
            return [int(item) for item in value]
        return [int(item.strip()) for item in str(value).split(",") if item.strip()]

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()
