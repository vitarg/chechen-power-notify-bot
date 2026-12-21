from __future__ import annotations

import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    BotCommandScopeDefault,
    MenuButtonCommands,
    MenuButtonWebApp,
    WebAppInfo,
)

logger = logging.getLogger(__name__)

MINIAPP_BUTTON_TEXT = "Открыть приложение"

USER_COMMANDS = [
    BotCommand(command="start", description="Начать работу"),
    BotCommand(command="zones", description="Подписки на зоны"),
    BotCommand(command="add_address", description="Подобрать подписки по адресу"),
    BotCommand(command="settings", description="Настройки уведомлений"),
    BotCommand(command="history", description="Последние уведомления"),
    BotCommand(command="help", description="Помощь"),
    BotCommand(command="delete_me", description="Удалить мои данные"),
]

ADMIN_COMMANDS = [
    BotCommand(command="admin", description="Панель администратора"),
    BotCommand(command="sync", description="Запустить синхронизацию"),
    BotCommand(command="sync_dry_run", description="Проверить синхронизацию без рассылки"),
    BotCommand(command="latest", description="Последние отключения"),
    BotCommand(command="clarify", description="Уточнить статус работ по карточке"),
    BotCommand(command="stats", description="Статистика"),
    BotCommand(command="sources", description="Статус источника"),
    BotCommand(command="broadcast", description="Рассылка пользователям"),
]


async def setup_bot_commands(bot: Bot, admin_ids: list[int], miniapp_url: str | None = None) -> None:
    await bot.set_my_commands(USER_COMMANDS, scope=BotCommandScopeDefault())
    for admin_id in admin_ids:
        try:
            await bot.set_my_commands(
                USER_COMMANDS + ADMIN_COMMANDS,
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except TelegramAPIError:
            logger.warning("Failed to set admin commands for chat_id=%s", admin_id, exc_info=True)
    try:
        if miniapp_url:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(text=MINIAPP_BUTTON_TEXT, web_app=WebAppInfo(url=miniapp_url))
            )
        else:
            current = await bot.get_chat_menu_button()
            if isinstance(current, MenuButtonWebApp) and current.text in {MINIAPP_BUTTON_TEXT, "Карта отключений"}:
                await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except TelegramAPIError:
        logger.warning("Failed to configure the map menu button", exc_info=True)
