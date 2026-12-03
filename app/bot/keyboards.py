from __future__ import annotations

from collections.abc import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.bot.commands import MINIAPP_BUTTON_TEXT
from app.subscriptions.catalog import ZoneCatalogEntry


def miniapp_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=MINIAPP_BUTTON_TEXT, web_app=WebAppInfo(url=url))]]
    )


def start_keyboard(miniapp_url: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if miniapp_url:
        rows.append([InlineKeyboardButton(text=MINIAPP_BUTTON_TEXT, web_app=WebAppInfo(url=miniapp_url))])
        rows.append([InlineKeyboardButton(text="Выбрать зоны в чате", callback_data="zone:open")])
    else:
        rows.append([InlineKeyboardButton(text="Выбрать зоны", callback_data="zone:open")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_panel_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Открыть админку", web_app=WebAppInfo(url=url))]]
    )


def address_confirm_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Сохранить так", callback_data="address:confirm"),
                InlineKeyboardButton(text="Уточнить", callback_data="address:retry"),
            ]
        ]
    )


def addresses_keyboard(address_ids: list[int]) -> InlineKeyboardMarkup | None:
    if not address_ids:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"Удалить #{address_id}", callback_data=f"address:delete:{address_id}")]
            for address_id in address_ids
        ]
    )


_ZONE_KIND_BUTTONS = (
    ("district", "Районы"),
    ("settlement", "Нас. пункты"),
    ("street", "Улицы Грозного"),
)


def zone_catalog_keyboard(
    entries: Sequence[ZoneCatalogEntry],
    page: int,
    page_size: int = 8,
    *,
    search_mode: bool = False,
    active_kind: str = "all",
) -> InlineKeyboardMarkup:
    start = page * page_size
    visible = entries[start : start + page_size]
    rows = [
        [
            InlineKeyboardButton(
                text=_zone_button_text(entry),
                callback_data=f"zone:add:{entry.selection_key}",
            )
        ]
        for entry in visible
    ]
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="← Назад", callback_data=f"zone:page:{page - 1}"))
    if start + page_size < len(entries):
        navigation.append(InlineKeyboardButton(text="Далее →", callback_data=f"zone:page:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append(
        [
            InlineKeyboardButton(
                text=f"✓ {label}" if active_kind == kind else label,
                callback_data=f"zone:kind:{kind}",
            )
            for kind, label in _ZONE_KIND_BUTTONS
        ]
    )
    rows.append([InlineKeyboardButton(text="🔎 Найти зону", callback_data="zone:search")])
    if search_mode or active_kind != "all":
        rows.append([InlineKeyboardButton(text="📋 Полный список", callback_data="zone:all")])
    rows.append([InlineKeyboardButton(text="Готово", callback_data="zone:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _zone_button_text(entry: ZoneCatalogEntry) -> str:
    suffix = f" · {entry.last_mentioned_on:%d.%m.%Y}" if entry.last_mentioned_on else ""
    available = 64 - len("➕ ") - len(suffix)
    name = entry.display_name
    if len(name) > available:
        name = name[: max(available - 1, 1)].rstrip() + "…"
    return f"➕ {name}{suffix}"


def zone_subscriptions_keyboard(subscription_ids: list[int]) -> InlineKeyboardMarkup | None:
    if not subscription_ids:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"Отменить подписку #{subscription_id}",
                    callback_data=f"zone:delete:{subscription_id}",
                )
            ]
            for subscription_id in subscription_ids
        ]
    )


def broadcast_confirm_keyboard(broadcast_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Отправить", callback_data=f"broadcast:send:{broadcast_id}"),
                InlineKeyboardButton(text="Отменить", callback_data=f"broadcast:cancel:{broadcast_id}"),
            ]
        ]
    )
