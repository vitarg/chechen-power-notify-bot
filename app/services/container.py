from __future__ import annotations

from dataclasses import dataclass, field

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.admin.logging_hub import AdminLogHub
from app.config import Settings


@dataclass(frozen=True)
class AppContainer:
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    bot: Bot
    log_hub: AdminLogHub = field(default_factory=AdminLogHub)

