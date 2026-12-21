from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.admin.logging_hub import AdminLogHub
from app.config import Settings
from app.services.delivery import DeliveryService
from app.services.sync import SyncService


@dataclass(frozen=True)
class AppContainer:
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    bot: Bot
    log_hub: AdminLogHub = field(default_factory=AdminLogHub)

    @cached_property
    def delivery(self):
        return DeliveryService(self.settings, self.session_factory, self.bot)

    @cached_property
    def sync(self):
        return SyncService(
            settings=self.settings, session_factory=self.session_factory, delivery=self.delivery, log_hub=self.log_hub
        )
