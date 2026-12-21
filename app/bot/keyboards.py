from __future__ import annotations

from collections.abc import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.bot.commands import MINIAPP_BUTTON_TEXT
from app.services.notification_prefs import QUIET_HOURS_PRESETS
from app.subscriptions.catalog import ZoneCatalogEntry, ZoneTerritory
from app.subscriptions.reference import district_subscription_mode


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


def share_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Поделиться", url=url)]])


def admin_panel_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Открыть админку", web_app=WebAppInfo(url=url))]]
    )


def address_suggestions_keyboard(entries: Sequence[ZoneCatalogEntry]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(
                text=_zone_button_text(entry),
                callback_data=f"zone:add:{entry.selection_key}",
            )
        ]
        for entry in entries
    ]
    rows.append(
        [
            InlineKeyboardButton(text="🔎 Другой адрес", callback_data="address:retry"),
            InlineKeyboardButton(text="📋 Все зоны", callback_data="zone:open"),
        ]
    )
    if entries:
        rows.append([InlineKeyboardButton(text="Готово", callback_data="zone:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def addresses_keyboard(address_ids: list[int]) -> InlineKeyboardMarkup | None:
    if not address_ids:
        return None
    rows = [
        [InlineKeyboardButton(text=f"Удалить #{address_id}", callback_data=f"address:delete:{address_id}")]
        for address_id in address_ids
    ]
    rows.append([InlineKeyboardButton(text="🔎 Подобрать подписки по адресу", callback_data="address:retry")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
    rows.append(
        [
            InlineKeyboardButton(text="🗺 По районам", callback_data="zone:tree"),
            InlineKeyboardButton(text="🔥 Популярные", callback_data="zone:popular"),
            InlineKeyboardButton(text="🔎 Найти", callback_data="zone:search"),
        ]
    )
    if search_mode or active_kind != "all":
        rows.append([InlineKeyboardButton(text="📋 Полный список", callback_data="zone:all")])
    rows.append([InlineKeyboardButton(text="Готово", callback_data="zone:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def zone_popular_keyboard(entries: Sequence[ZoneCatalogEntry]) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=_zone_button_text(entry),
                callback_data=f"zone:add:{entry.selection_key}",
            )
        ]
        for entry in entries
    ]
    rows.append(
        [
            InlineKeyboardButton(text="🗺 По районам", callback_data="zone:tree"),
            InlineKeyboardButton(text="🔎 Найти зону", callback_data="zone:search"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="📋 Полный список", callback_data="zone:all"),
            InlineKeyboardButton(text="Готово", callback_data="zone:done"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def zone_territories_keyboard(
    territories: Sequence[ZoneTerritory],
    page: int = 0,
    page_size: int = 9,
) -> InlineKeyboardMarkup:
    start = page * page_size
    visible = territories[start : start + page_size]
    rows: list[list[InlineKeyboardButton]] = []
    for item in visible:
        if item.id == "грозный":
            label = f"🏙 {item.name} ({item.district_count} р-нов · {item.street_count} ул.)"
        else:
            label = f"📍 {item.name} ({item.settlement_count})"
        rows.append([InlineKeyboardButton(text=label[:64], callback_data=f"zone:t:{item.id}")])
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="← Назад", callback_data=f"zone:tpage:{page - 1}"))
    if start + page_size < len(territories):
        navigation.append(InlineKeyboardButton(text="Далее →", callback_data=f"zone:tpage:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append(
        [
            InlineKeyboardButton(text="🔥 Популярные", callback_data="zone:popular"),
            InlineKeyboardButton(text="🔎 Найти зону", callback_data="zone:search"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="📋 Полный список", callback_data="zone:all"),
            InlineKeyboardButton(text="Готово", callback_data="zone:done"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def zone_territory_detail_keyboard(
    entries: Sequence[ZoneCatalogEntry],
    page: int = 0,
    *,
    territory_id: str,
    city_districts: Sequence[ZoneCatalogEntry] = (),
    page_size: int = 8,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if territory_id == "грозный" and page == 0:
        for district in city_districts:
            if district.map_id:
                rows.append(
                    [
                        InlineKeyboardButton(
                            text=f"🗺 {district.display_name} ›",
                            callback_data=f"zone:cd:{district.map_id}",
                        )
                    ]
                )
    start = page * page_size
    visible = entries[start : start + page_size]
    for entry in visible:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_zone_button_text(entry),
                    callback_data=f"zone:add:{entry.selection_key}",
                )
            ]
        )
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="← Назад", callback_data=f"zone:tdpage:{page - 1}"))
    if start + page_size < len(entries):
        navigation.append(InlineKeyboardButton(text="Далее →", callback_data=f"zone:tdpage:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append(
        [
            InlineKeyboardButton(text="← Все территории", callback_data="zone:tree"),
            InlineKeyboardButton(text="🔎 Найти", callback_data="zone:search"),
        ]
    )
    rows.append([InlineKeyboardButton(text="Готово", callback_data="zone:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def zone_city_district_keyboard(
    entries: Sequence[ZoneCatalogEntry],
    page: int = 0,
    page_size: int = 8,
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
        navigation.append(InlineKeyboardButton(text="← Назад", callback_data=f"zone:cdpage:{page - 1}"))
    if start + page_size < len(entries):
        navigation.append(InlineKeyboardButton(text="Далее →", callback_data=f"zone:cdpage:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append(
        [
            InlineKeyboardButton(text="← Грозный", callback_data="zone:t:грозный"),
            InlineKeyboardButton(text="← Территории", callback_data="zone:tree"),
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(text="🔎 Найти зону", callback_data="zone:search"),
            InlineKeyboardButton(text="Готово", callback_data="zone:done"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _zone_button_text(entry: ZoneCatalogEntry) -> str:
    suffix = f" · {entry.last_mentioned_on:%d.%m.%Y}" if entry.last_mentioned_on else ""
    available = 64 - len("➕ ") - len(suffix)
    name = entry.display_name
    if len(name) > available:
        name = name[: max(available - 1, 1)].rstrip() + "…"
    return f"➕ {name}{suffix}"


def zone_subscriptions_keyboard(subscriptions: Sequence) -> InlineKeyboardMarkup | None:
    if not subscriptions:
        return None
    rows: list[list[InlineKeyboardButton]] = []
    for item in subscriptions:
        if isinstance(item, int):
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"Отменить подписку #{item}",
                        callback_data=f"zone:delete:{item}",
                    )
                ]
            )
            continue
        mode = district_subscription_mode(item.normalized_name)
        if mode is not None:
            target = "full" if mode == "all" else "all"
            next_label = f"#{item.id}: только весь" if mode == "all" else f"#{item.id}: все упоминания"
            rows.append(
                [
                    InlineKeyboardButton(
                        text=next_label, callback_data=f"zone:mode:{item.id}.{item.mode_version or 0}:{target}"
                    ),
                    InlineKeyboardButton(text=f"Удалить #{item.id}", callback_data=f"zone:delete:{item.id}"),
                ]
            )
        else:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"Отменить подписку #{item.id}",
                        callback_data=f"zone:delete:{item.id}",
                    )
                ]
            )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def notification_settings_keyboard(
    *,
    version: int = 0,
    reminders_enabled: bool,
    quiet_hours_start: int | None,
    quiet_hours_end: int | None,
) -> InlineKeyboardMarkup:
    reminder_label = (
        "🔔 Напомнить заранее: Вкл" if reminders_enabled else "🔕 Напомнить заранее: Выкл"
    )
    quiet_row = [
        InlineKeyboardButton(
            text=f"✓ {label}" if (quiet_hours_start, quiet_hours_end) == (start, end) else label,
            callback_data=f"settings:quiet:{start}:{end}:{version}",
        )
        for label, start, end in QUIET_HOURS_PRESETS
    ]
    off_active = quiet_hours_start is None or quiet_hours_end is None
    rows = [
        [
            InlineKeyboardButton(
                text=reminder_label, callback_data=f"settings:reminders:{int(not reminders_enabled)}:{version}"
            )
        ],
        quiet_row,
        [
            InlineKeyboardButton(
                text="✓ Без отсрочки" if off_active else "Без отсрочки",
                callback_data=f"settings:quiet:off:{version}",
            )
        ],
        [InlineKeyboardButton(text="Готово", callback_data="settings:done")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def broadcast_confirm_keyboard(broadcast_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Отправить", callback_data=f"broadcast:send:{broadcast_id}"),
                InlineKeyboardButton(text="Отменить", callback_data=f"broadcast:cancel:{broadcast_id}"),
            ]
        ]
    )
