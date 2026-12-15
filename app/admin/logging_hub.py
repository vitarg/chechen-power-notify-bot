from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from app.db.models import AdminLog

if TYPE_CHECKING:
    from aiogram import Bot
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.config import Settings

MOSCOW = ZoneInfo("Europe/Moscow")
LEVEL_ICONS = {
    "ERROR": "🔴",
    "CRITICAL": "🔴",
    "WARNING": "🟡",
    "INFO": "🟢",
    "DEBUG": "⚪",
}
DEDUP_WINDOW_SECONDS = 60.0
POLLING_TIMEOUT_WINDOW_SECONDS = 3600.0


@dataclass(frozen=True)
class LogEntry:
    timestamp: datetime
    level: str
    category: str
    logger_name: str
    message: str
    details: dict[str, Any] | None = None
    source: str = "memory"

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "level": self.level,
            "category": self.category,
            "logger": self.logger_name,
            "message": self.message,
            "details": self.details,
            "source": self.source,
        }


def _infer_category(logger_name: str) -> str:
    name = logger_name.lower()
    if "sync" in name or "chechenenergo" in name or "scheduler" in name:
        return "sync"
    if "bot" in name or "aiogram" in name:
        return "bot"
    if "miniapp" in name:
        return "miniapp"
    if "admin" in name:
        return "admin"
    if "db" in name or "sqlalchemy" in name:
        return "db"
    return "system"


class AdminLogHub:
    """Хранит живую ленту логов в памяти, пишет важные события в БД и шлёт алерты в Telegram."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        bot: Bot | None = None,
        maxlen: int = 500,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._bot = bot
        self._buffer: deque[LogEntry] = deque(maxlen=maxlen)
        self._alert_deadlines: dict[str, float] = {}
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._handler: AdminLogHandler | None = None

    def bind(
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        bot: Bot,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._bot = bot

    def install_logging_handler(self, level: int = logging.INFO) -> logging.Handler:
        if self._handler is None:
            self._handler = AdminLogHandler(self)
            self._handler.setLevel(level)
            logging.getLogger().addHandler(self._handler)
        return self._handler

    def uninstall_logging_handler(self) -> None:
        if self._handler is not None:
            logging.getLogger().removeHandler(self._handler)
            self._handler = None

    def push_from_logging(self, record: logging.LogRecord) -> None:
        if record.name == __name__ or record.name.startswith("app.admin.logging_hub"):
            return
        message = record.getMessage()
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            message = f"{message} ({type(exc).__name__}: {exc})"
        level = record.levelname.upper()
        category = _infer_category(record.name)
        tz = self._settings.tz if self._settings else MOSCOW
        entry = LogEntry(
            timestamp=datetime.fromtimestamp(record.created, tz=tz),
            level=level,
            category=category,
            logger_name=record.name,
            message=message[:4000],
            source="memory",
        )
        self._buffer.appendleft(entry)

        if record.levelno >= logging.WARNING:
            self._schedule(self._persist_entry(entry))
        if record.levelno >= logging.ERROR:
            self._schedule(self._notify_telegram(entry, force=True))

    async def record_event(
        self,
        level: str,
        category: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        notify_telegram: bool = False,
        logger_name: str = "app.events",
    ) -> LogEntry:
        tz = self._settings.tz if self._settings else MOSCOW
        entry = LogEntry(
            timestamp=datetime.now(tz),
            level=level.upper(),
            category=category,
            logger_name=logger_name,
            message=message[:4000],
            details=details,
            source="event",
        )
        self._buffer.appendleft(entry)
        await self._persist_entry(entry)
        if notify_telegram or entry.level in {"ERROR", "CRITICAL"}:
            await self._notify_telegram(entry, force=entry.level in {"ERROR", "CRITICAL"})
        return entry

    async def send_test_alert(self) -> int:
        entry = await self.record_event(
            "INFO",
            "admin",
            "Тестовое уведомление из админки: доставка логов в Telegram работает.",
            notify_telegram=False,
        )
        return await self._notify_telegram(entry, force=True, bypass_dedup=True)

    def recent_memory_logs(
        self,
        *,
        level: str | None = None,
        category: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        level_filter = level.upper() if level and level.upper() != "ALL" else None
        category_filter = category.lower() if category and category.lower() != "all" else None
        q = query.strip().lower() if query and query.strip() else None
        items: list[dict[str, Any]] = []
        for entry in self._buffer:
            if level_filter and entry.level != level_filter:
                continue
            if category_filter and entry.category != category_filter:
                continue
            if q and q not in entry.message.lower() and q not in entry.logger_name.lower():
                continue
            items.append(entry.to_dict())
            if len(items) >= limit:
                break
        return items

    def _schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        task = loop.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _persist_entry(self, entry: LogEntry) -> None:
        if self._session_factory is None:
            return
        try:
            async with self._session_factory() as session:
                session.add(
                    AdminLog(
                        created_at=entry.timestamp,
                        level=entry.level[:16],
                        category=entry.category[:64],
                        logger_name=entry.logger_name[:128],
                        message=entry.message,
                        details=entry.details,
                    )
                )
                await session.commit()
        except Exception:
            # Никогда не ломаем основной поток из-за записи лога
            pass

    async def _notify_telegram(
        self,
        entry: LogEntry,
        *,
        force: bool = False,
        bypass_dedup: bool = False,
    ) -> int:
        if self._bot is None or self._settings is None:
            return 0
        if not force and not self._settings.admin_notify_events:
            return 0

        targets = self._alert_targets()
        if not targets:
            return 0

        dedup_key = f"{entry.level}:{entry.logger_name}:{entry.category}:{entry.message[:160]}"
        deadline = None
        if not bypass_dedup:
            now = time.monotonic()
            if now < self._alert_deadlines.get(dedup_key, 0):
                return 0
            window = DEDUP_WINDOW_SECONDS
            if (
                entry.logger_name == "aiogram.dispatcher"
                and entry.message.startswith("Failed to fetch updates - TelegramNetworkError:")
                and entry.message.endswith("Request timeout error")
            ):
                window = POLLING_TIMEOUT_WINDOW_SECONDS
            deadline = now + window
            self._alert_deadlines[dedup_key] = deadline
            if len(self._alert_deadlines) > 200:
                self._alert_deadlines = {k: v for k, v in self._alert_deadlines.items() if v > now}

        icon = LEVEL_ICONS.get(entry.level, "ℹ️")
        timestamp = entry.timestamp.strftime("%d.%m %H:%M:%S")
        text = f"{icon} [{entry.level} · {entry.category}] {timestamp}\n{entry.message[:3500]}"
        sent = 0
        for chat_id in targets:
            try:
                await self._bot.send_message(chat_id, text)
                sent += 1
            except Exception:
                pass
        if not sent and deadline is not None and self._alert_deadlines.get(dedup_key) == deadline:
            self._alert_deadlines.pop(dedup_key)
        return sent

    def _alert_targets(self) -> list[int]:
        if self._settings is None:
            return []
        if self._settings.admin_log_chat_id is not None:
            return [self._settings.admin_log_chat_id]
        return list(self._settings.admin_ids)


class AdminLogHandler(logging.Handler):
    def __init__(self, hub: AdminLogHub) -> None:
        super().__init__()
        self._hub = hub

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._hub.push_from_logging(record)
        except Exception:
            pass
