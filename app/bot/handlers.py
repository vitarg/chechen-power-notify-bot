from __future__ import annotations

import re
from secrets import token_hex
from urllib.parse import urlsplit, urlunsplit

from aiogram import Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.admin import service as admin_service
from app.admin.logging_hub import AdminLogHub
from app.admin.notification_report import notification_report
from app.bot.keyboards import (
    address_suggestions_keyboard,
    addresses_keyboard,
    admin_panel_keyboard,
    broadcast_confirm_keyboard,
    notification_settings_keyboard,
    start_keyboard,
    zone_catalog_keyboard,
    zone_city_district_keyboard,
    zone_popular_keyboard,
    zone_subscriptions_keyboard,
    zone_territories_keyboard,
    zone_territory_detail_keyboard,
)
from app.bot.states import AddAddress, BroadcastFlow, ZoneSubscription
from app.db import repositories as repo
from app.db.models import Broadcast
from app.services.clarifications import review
from app.services.container import AppContainer
from app.services.delivery import enqueue_broadcast
from app.services.messages import format_history_item, format_interval, source_excerpt
from app.services.notification_prefs import format_quiet_hours, validate_quiet_hours
from app.sources.links import validated_source_url
from app.subscriptions.address_wizard import suggest_zones_for_address
from app.subscriptions.catalog import ZoneCatalog, ZoneCatalogEntry, zone_selection_key
from app.subscriptions.reference import canonical_subscription_term, district_subscription_mode

user_router = Router(name="user")
admin_router = Router(name="admin")


def include_routers(dispatcher: Dispatcher) -> None:
    dispatcher.include_router(admin_router)
    dispatcher.include_router(user_router)


def _is_admin(container: AppContainer, telegram_id: int) -> bool:
    return telegram_id in container.settings.admin_ids


def _get_log_hub(container: AppContainer) -> AdminLogHub | None:
    hub = getattr(container, "log_hub", None)
    return hub if isinstance(hub, AdminLogHub) else None


@user_router.message(Command("start"))
async def start(
    message: Message, state: FSMContext, container: AppContainer, command: CommandObject
) -> None:
    payload = command.args
    source = payload if payload and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", payload) else None
    is_new_user = False
    async with container.session_factory() as session:
        existing = await repo.get_user_by_telegram_id(session, message.from_user.id)
        is_new_user = existing is None
        await repo.upsert_user(
            session,
            telegram_id=message.from_user.id,
            first_name=message.from_user.first_name,
            username=message.from_user.username,
            start_source=source,
            allow_new=message.chat.type == ChatType.PRIVATE,
            permission_at=message.date if message.chat.type == ChatType.PRIVATE else None,
        )
        await session.commit()
    container.delivery.wake()
    if is_new_user and (hub := _get_log_hub(container)) is not None:
        who = message.from_user.first_name or "Без имени"
        uname = f" (@{message.from_user.username})" if message.from_user.username else ""
        await hub.record_event(
            "INFO",
            "bot",
            f"Новый пользователь бота: {who}{uname} [ID {message.from_user.id}]",
            details={"telegram_id": message.from_user.id, "username": message.from_user.username},
            notify_telegram=True,
        )
    await state.clear()
    map_url = container.settings.miniapp_url
    if map_url and message.chat.type == ChatType.PRIVATE:
        await message.answer(
            "Привет! Я присылаю уведомления о плановых отключениях света.\n\n"
            "Откройте мини-приложение, чтобы выбрать зону для уведомлений или посмотреть отключения на карте. "
            "Также зоны можно настроить прямо в чате — через кнопку ниже или команду /zones.",
            reply_markup=start_keyboard(map_url),
        )
    elif message.chat.type == ChatType.PRIVATE:
        await message.answer(
            "Привет! Я присылаю уведомления о плановых отключениях света.\n\n"
            "Выберите зоны отключений через кнопку ниже или команду /zones, чтобы получать уведомления.",
            reply_markup=start_keyboard(None),
        )
    else:
        await message.answer(
            "Привет! Я присылаю уведомления о плановых отключениях света.\n\n"
            "Настроить подписки на зоны можно командой /zones."
        )


_KIND_LABELS = {
    "district": "район",
    "settlement": "населённый пункт",
    "street": "улица Грозного",
    "zone": "зона",
}


def format_address_suggestions(raw_text: str, entries: tuple[ZoneCatalogEntry, ...]) -> str:
    if not entries:
        return (
            f"По адресу «{raw_text}» точных совпадений в справочнике не нашлось "
            "(названия с опечатками бот не угадывает).\n\n"
            "Попробуйте уточнить район или населённый пункт, либо выберите зону вручную в /zones."
        )
    lines = [f"По адресу «{raw_text}» нашёл в справочнике:"]
    for entry in entries:
        kind_label = _KIND_LABELS.get(entry.kind, "зона")
        lines.append(f"• {entry.display_name} ({kind_label})")
    lines.append("")
    lines.append("Нажмите на нужные зоны ниже, чтобы оформить подписку (автоматически ничего не подключается):")
    return "\n".join(lines)


@user_router.message(Command("add_address"))
async def add_address(message: Message, state: FSMContext) -> None:
    await state.set_state(AddAddress.waiting_for_address)
    await message.answer(
        "Отправьте адрес текстом — например: «Грозный, Ахматовский район, ул. Попова» "
        "или «Веденский район, с. Белгатой».\n\n"
        "Я найду точные совпадения в справочнике районов, населённых пунктов и улиц Грозного "
        "и предложу подтвердить подписки."
    )


@user_router.message(AddAddress.waiting_for_address, F.text, ~F.text.startswith("/"))
async def address_text(message: Message, state: FSMContext, container: AppContainer) -> None:
    raw_text = (message.text or "").strip()
    if not raw_text:
        await message.answer("Введите адрес текстом.")
        return
    catalog = await _load_zone_catalog(container)
    suggestions = suggest_zones_for_address(raw_text, catalog)
    await state.set_state(ZoneSubscription.waiting_for_selection)
    await state.update_data(zone_kind="all", zone_page=0, zone_search_query=None)
    await message.answer(
        format_address_suggestions(suggestions.raw_text, suggestions.entries),
        reply_markup=address_suggestions_keyboard(suggestions.entries),
    )


@user_router.callback_query(F.data == "address:retry")
async def retry_address(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddAddress.waiting_for_address)
    await callback.message.answer(
        "Отправьте адрес текстом (например: «Ахматовский район, ул. Попова» или «с. Валерик»)."
    )
    await callback.answer()


@user_router.message(Command("addresses"))
async def addresses(message: Message, container: AppContainer) -> None:
    async with container.session_factory() as session:
        items = await repo.list_user_addresses(session, message.from_user.id)
    if not items:
        await message.answer(
            "Сохранённых адресов-заметок нет.\n"
            "Для настройки уведомлений используйте /add_address (подбор по адресу) или /zones (полный каталог)."
        )
        return
    lines = [
        "Ваши сохранённые ранее адреса-заметки (уведомления по ним не отправляются — "
        "настройте подписки через /add_address или /zones):"
    ]
    for item in items:
        lines.append(f"#{item.id} {item.title}: {item.raw_text}")
    await message.answer(
        "\n".join(lines),
        reply_markup=addresses_keyboard([item.id for item in items]),
    )


@user_router.message(Command("zones"))
async def zones(message: Message, state: FSMContext, container: AppContainer) -> None:
    await _send_zones_menu(message, message.from_user.id, state, container)


@user_router.callback_query(F.data == "zone:open")
async def open_zones(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    await _send_zones_menu(callback.message, callback.from_user.id, state, container)
    await callback.answer()


def _format_user_zones_text(subscriptions: list) -> str:
    lines = ["Ваши зоны:"]
    for item in subscriptions:
        mode = district_subscription_mode(item.normalized_name)
        if mode == "full":
            lines.append(f"#{item.id} {item.display_name} — только весь район")
        elif mode == "all":
            lines.append(f"#{item.id} {item.display_name} — все упоминания")
        else:
            lines.append(f"#{item.id} {item.display_name}")
    return "\n".join(lines)


async def _send_zones_menu(
    message: Message,
    telegram_id: int,
    state: FSMContext,
    container: AppContainer,
) -> None:
    async with container.session_factory() as session:
        subscriptions = await repo.list_user_zone_subscriptions(session, telegram_id)
    if subscriptions:
        await message.answer(
            _format_user_zones_text(subscriptions),
            reply_markup=zone_subscriptions_keyboard(subscriptions),
        )
    await _show_zone_catalog(message, state, container)


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:page:"))
async def zone_page(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    data = await state.get_data()
    kind = str(data.get("zone_kind") or "all")
    search_query = data.get("zone_search_query")
    catalog = await _load_zone_catalog(container)
    options = _filtered_zone_entries(catalog, kind=kind, search_query=search_query)
    page = int(callback.data.rsplit(":", 1)[1])
    if not options or page < 0 or page * 8 >= len(options):
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    await state.update_data(zone_page=page)
    await callback.message.edit_reply_markup(
        reply_markup=zone_catalog_keyboard(
            options,
            page,
            search_mode=bool(search_query),
            active_kind=kind,
        )
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:kind:"))
@user_router.callback_query(ZoneSubscription.waiting_for_search, F.data.startswith("zone:kind:"))
async def zone_kind_filter(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    data = await state.get_data()
    requested = callback.data.rsplit(":", 1)[1]
    if requested not in {"district", "settlement", "street"}:
        await callback.answer()
        return
    current_kind = str(data.get("zone_kind") or "all")
    next_kind = "all" if current_kind == requested else requested
    search_query = data.get("zone_search_query")
    catalog = await _load_zone_catalog(container)
    options = _filtered_zone_entries(catalog, kind=next_kind, search_query=search_query)
    await state.set_state(ZoneSubscription.waiting_for_selection)
    await state.update_data(zone_kind=next_kind, zone_page=0)
    await callback.message.edit_reply_markup(
        reply_markup=zone_catalog_keyboard(
            options,
            page=0,
            search_mode=bool(search_query),
            active_kind=next_kind,
        )
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data == "zone:popular")
@user_router.callback_query(ZoneSubscription.waiting_for_search, F.data == "zone:popular")
async def zone_popular(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    async with container.session_factory() as session:
        catalog = await repo.get_available_zone_catalog(session)
        popular_raw = await repo.list_popular_zone_keys(session)
        saved = await repo.list_user_zone_subscriptions(session, callback.from_user.id)
    saved_keys = {
        zone_selection_key(canonical_subscription_term(item.normalized_name))
        for item in saved
    }
    popular_entries = [
        entry
        for item in popular_raw
        if (entry := catalog.get_by_selection_key(str(item["key"]))) is not None
        and entry.selection_key not in saved_keys
    ]
    if not popular_entries:
        popular_entries = [
            entry
            for item in popular_raw
            if (entry := catalog.get_by_selection_key(str(item["key"]))) is not None
        ]
    if not popular_entries:
        await callback.answer("Популярные зоны появятся, когда накопится больше подписок.", show_alert=True)
        return
    await state.set_state(ZoneSubscription.waiting_for_selection)
    await state.update_data(zone_view="popular", zone_page=0)
    await callback.message.edit_text(
        "Часто выбирают другие пользователи — нажмите на зону, чтобы подписаться в один клик:",
        reply_markup=zone_popular_keyboard(popular_entries),
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data == "zone:tree")
@user_router.callback_query(ZoneSubscription.waiting_for_search, F.data == "zone:tree")
async def zone_tree(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    catalog = await _load_zone_catalog(container)
    territories = catalog.territories()
    if not territories:
        await callback.answer("Справочник территорий пуст.", show_alert=True)
        return
    await state.set_state(ZoneSubscription.waiting_for_selection)
    await state.update_data(zone_view="tree", zone_page=0, zone_territory=None, zone_city_district=None)
    await callback.message.edit_text(
        "Выберите территорию — Грозный (с районами и улицами) или муниципальный район:",
        reply_markup=zone_territories_keyboard(territories, page=0),
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:tpage:"))
async def zone_tree_page(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    catalog = await _load_zone_catalog(container)
    territories = catalog.territories()
    page = int(callback.data.rsplit(":", 1)[1])
    if not territories or page < 0 or page * 9 >= len(territories):
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    await state.update_data(zone_view="tree", zone_page=page)
    await callback.message.edit_reply_markup(reply_markup=zone_territories_keyboard(territories, page=page))
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:t:"))
async def zone_territory_open(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    territory_id = callback.data.split(":", 2)[2]
    catalog = await _load_zone_catalog(container)
    territory = next((item for item in catalog.territories() if item.id == territory_id), None)
    entries = catalog.entries_for_territory(territory_id)
    if territory is None or not entries:
        await callback.answer("Территория не найдена.", show_alert=True)
        return
    await state.update_data(
        zone_view="territory",
        zone_territory=territory_id,
        zone_city_district=None,
        zone_page=0,
    )
    city_districts = catalog.city_districts() if territory_id == "грозный" else ()
    prompt = (
        f"{territory.name}\nВыберите район Грозного (чтобы открыть улицы) или нажмите ➕ для подписки:"
        if territory_id == "грозный"
        else f"{territory.name}\nПодпишитесь на весь район или выберите конкретный населённый пункт:"
    )
    await callback.message.edit_text(
        prompt,
        reply_markup=zone_territory_detail_keyboard(
            entries,
            page=0,
            territory_id=territory_id,
            city_districts=city_districts,
        ),
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:tdpage:"))
async def zone_territory_page(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    data = await state.get_data()
    territory_id = data.get("zone_territory")
    if not territory_id:
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    catalog = await _load_zone_catalog(container)
    entries = catalog.entries_for_territory(str(territory_id))
    page = int(callback.data.rsplit(":", 1)[1])
    if not entries or page < 0 or page * 8 >= len(entries):
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    await state.update_data(zone_page=page)
    city_districts = catalog.city_districts() if territory_id == "грозный" else ()
    await callback.message.edit_reply_markup(
        reply_markup=zone_territory_detail_keyboard(
            entries,
            page=page,
            territory_id=str(territory_id),
            city_districts=city_districts,
        )
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:cd:"))
async def zone_city_district_open(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    district_id = callback.data.split(":", 2)[2]
    catalog = await _load_zone_catalog(container)
    entries = catalog.entries_for_city_district(district_id)
    if not entries:
        await callback.answer("Район не найден.", show_alert=True)
        return
    await state.update_data(
        zone_view="city_district",
        zone_territory="грозный",
        zone_city_district=district_id,
        zone_page=0,
    )
    district_name = entries[0].display_name
    street_count = sum(1 for item in entries if item.kind == "street")
    await callback.message.edit_text(
        f"Грозный · {district_name} (улиц: {street_count})\n"
        "Можно подписаться на весь район или выбрать конкретную улицу:",
        reply_markup=zone_city_district_keyboard(entries, page=0),
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:cdpage:"))
async def zone_city_district_page(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    data = await state.get_data()
    district_id = data.get("zone_city_district")
    if not district_id:
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    catalog = await _load_zone_catalog(container)
    entries = catalog.entries_for_city_district(str(district_id))
    page = int(callback.data.rsplit(":", 1)[1])
    if not entries or page < 0 or page * 8 >= len(entries):
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    await state.update_data(zone_page=page)
    await callback.message.edit_reply_markup(reply_markup=zone_city_district_keyboard(entries, page=page))
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data == "zone:search")
async def start_zone_search(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ZoneSubscription.waiting_for_search)
    await callback.message.answer(
        "Введите название района, населённого пункта или улицы Грозного "
        "(например: Ахматовский, Валерик, Попова)."
    )
    await callback.answer()


@user_router.message(
    ZoneSubscription.waiting_for_search,
    F.text,
    ~F.text.startswith("/"),
)
async def search_zone(message: Message, state: FSMContext, container: AppContainer) -> None:
    data = await state.get_data()
    kind = str(data.get("zone_kind") or "all")
    catalog = await _load_zone_catalog(container)
    result = catalog.search(message.text or "", kind=kind)
    if result.normalized_query is None:
        await message.answer("Введите непустой фрагмент названия зоны.")
        return
    if not result.entries and kind != "all":
        all_result = catalog.search(message.text or "")
        if all_result.entries:
            kind = "all"
            result = all_result
    await state.set_state(ZoneSubscription.waiting_for_selection)
    await state.update_data(
        zone_kind=kind,
        zone_page=0,
        zone_search_query=result.normalized_query,
    )
    if result.entries:
        text = (
            f"Найдено зон: {len(result.entries)}. Дата рядом с названием — "
            "последнее сохранённое упоминание."
        )
    else:
        text = "Точных вхождений не найдено. Похожие названия бот не подбирает."
    await message.answer(
        text,
        reply_markup=zone_catalog_keyboard(result.entries, page=0, search_mode=True, active_kind=kind),
    )


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data == "zone:all")
@user_router.callback_query(ZoneSubscription.waiting_for_search, F.data == "zone:all")
async def show_all_zones(callback: CallbackQuery, state: FSMContext, container: AppContainer) -> None:
    catalog = await _load_zone_catalog(container)
    if not catalog.entries:
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    await state.set_state(ZoneSubscription.waiting_for_selection)
    await state.update_data(
        zone_kind="all",
        zone_page=0,
        zone_search_query=None,
    )
    await callback.message.answer(
        "Полный список: районы, населённые пункты и улицы Грозного. "
        "Используйте фильтры или поиск ниже.",
        reply_markup=zone_catalog_keyboard(catalog.entries, page=0),
    )
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data.startswith("zone:add:"))
async def add_zone_subscription(
    callback: CallbackQuery,
    state: FSMContext,
    container: AppContainer,
) -> None:
    del state
    catalog = await _load_zone_catalog(container)
    selection_key = callback.data.rsplit(":", 1)[1]
    entry = catalog.get_by_selection_key(selection_key)
    if entry is None:
        await callback.answer("Список устарел. Откройте /zones заново.", show_alert=True)
        return
    async with container.session_factory() as session:
        user = await repo.upsert_user(
            session,
            telegram_id=callback.from_user.id,
            first_name=callback.from_user.first_name,
            username=callback.from_user.username,
            allow_new=callback.message.chat.type == ChatType.PRIVATE,
        )
        _subscription, created = await repo.add_user_zone_subscription(
            session,
            user=user,
            display_name=entry.display_name,
            normalized_name=entry.normalized_name,
        )
        await session.commit()
    container.delivery.wake()
    await callback.answer()
    await callback.message.answer(
        "Подписка сохранена. Если уже есть график, пришлём его без звука."
        if created
        else f"Подписка на «{entry.display_name}» уже есть."
    )


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data == "zone:done")
async def finish_zone_selection(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.answer("Настройка зон завершена. Изменить их можно командой /zones.")
    await callback.answer()


@user_router.callback_query(F.data.startswith("zone:mode:"))
async def toggle_zone_district_mode(callback: CallbackQuery, container: AppContainer) -> None:
    match = re.fullmatch(r"zone:mode:((\d+)\.\d+):(all|full)", callback.data)
    async with container.session_factory() as session:
        if match:
            await repo.set_district_mode(session, callback.from_user.id, int(match[2]), match[3], match[1])
            await session.commit()
        subscriptions = await repo.list_user_zone_subscriptions(session, callback.from_user.id)
    container.delivery.wake()
    await callback.answer()
    await _refresh(callback, _format_user_zones_text(subscriptions), zone_subscriptions_keyboard(subscriptions))


async def _refresh(callback, text, markup):
    try:
        await callback.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            raise


@user_router.callback_query(F.data.startswith("zone:delete:"))
async def delete_zone_subscription(callback: CallbackQuery, container: AppContainer) -> None:
    subscription_id = int(callback.data.rsplit(":", 1)[1])
    async with container.session_factory() as session:
        deleted = await repo.delete_user_zone_subscription(session, callback.from_user.id, subscription_id)
        await session.commit()
    container.delivery.wake()
    await callback.answer("Удалено" if deleted else "Подписка не найдена")
    await callback.message.answer("Подписка отменена." if deleted else "Подписка не найдена.")


@user_router.callback_query(F.data.startswith("address:delete:"))
async def delete_address(callback: CallbackQuery, container: AppContainer) -> None:
    address_id = int(callback.data.rsplit(":", 1)[1])
    async with container.session_factory() as session:
        deleted = await repo.delete_user_address(session, callback.from_user.id, address_id)
        await session.commit()
    container.delivery.wake()
    await callback.answer("Удалено" if deleted else "Адрес не найден")
    await callback.message.answer("Адрес удален." if deleted else "Адрес не найден.")


def format_notification_settings(
    *,
    reminders_enabled: bool,
    quiet_hours_start: int | None,
    quiet_hours_end: int | None,
) -> str:
    reminder_text = (
        "Напоминания включены. Обычно за час, для ранних работ — с вечера. "
        "При перерыве от 6 часов можем напомнить ещё раз. Если недавно сообщили, повторять не будем."
        if reminders_enabled
        else "Напоминания отключены. О новых отключениях и изменениях сообщим как обычно."
    )
    quiet_text = format_quiet_hours(quiet_hours_start, quiet_hours_end)
    if quiet_hours_start is None or quiet_hours_end is None:
        quiet_hint = "Сообщаем сразу. С 23:00 до 07:00 МСК — без звука."
    else:
        quiet_hint = (
            f"С {quiet_hours_start:02d}:00 до {quiet_hours_end:02d}:00 МСК откладываем сообщения, "
            "в том числе о работах на сегодня. Если работы уже идут или начнутся до "
            f"{(quiet_hours_end + 1) % 24:02d}:00, сообщим сразу без звука. Так же сообщим о срочных изменениях."
        )
    return (
        "Настройки уведомлений для всех мест\n\n"
        f"{reminder_text}\n\n"
        f"Тихие часы (МСК) — {quiet_text}. {quiet_hint}"
    )


def _settings_view(user):
    prefs = dict(
        reminders_enabled=user.reminders_enabled,
        quiet_hours_start=user.quiet_hours_start,
        quiet_hours_end=user.quiet_hours_end,
    )
    return format_notification_settings(**prefs), notification_settings_keyboard(version=user.settings_version, **prefs)


@user_router.message(Command("settings"))
async def settings_command(message: Message, container: AppContainer) -> None:
    async with container.session_factory() as session:
        user = await repo.upsert_user(
            session,
            telegram_id=message.from_user.id,
            first_name=message.from_user.first_name,
            username=message.from_user.username,
            allow_new=message.chat.type == ChatType.PRIVATE,
        )
        await session.commit()
    text, markup = _settings_view(user)
    await message.answer(text, reply_markup=markup)


@user_router.callback_query(F.data.startswith("settings:reminders"))
@user_router.callback_query(F.data.startswith("settings:quiet:"))
async def change_setting(callback: CallbackQuery, container: AppContainer) -> None:
    async with container.session_factory() as session:
        user = await repo.upsert_user(
            session,
            telegram_id=callback.from_user.id,
            first_name=callback.from_user.first_name,
            username=callback.from_user.username,
            allow_new=False,
        )
        version = str(user.settings_version)
        match callback.data.split(":"):
            case ["settings", "reminders", ("0" | "1") as target, v] if v == version:
                await repo.update_user_notification_settings(session, user, reminders_enabled=target == "1")
            case ["settings", "quiet", "off", v] if v == version:
                await repo.update_user_notification_settings(session, user, update_quiet_hours=True)
            case ["settings", "quiet", a, b, v] if v == version:
                try:
                    start, end = validate_quiet_hours(int(a), int(b))
                except ValueError:
                    await callback.answer("Неверный интервал")
                    return
                await repo.update_user_notification_settings(
                    session, user, quiet_hours_start=start, quiet_hours_end=end, update_quiet_hours=True
                )
        await session.commit()
    container.delivery.wake()
    await callback.answer()
    await _refresh(callback, *_settings_view(user))


@user_router.callback_query(F.data == "settings:done")
async def finish_settings(callback: CallbackQuery) -> None:
    await callback.answer("Настройки сохранены")
    await callback.message.answer("Настройки уведомлений сохранены. Изменить их можно командой /settings.")


@user_router.message(Command("history"))
async def history(message: Message, container: AppContainer) -> None:
    async with container.session_factory() as session:
        items = await repo.user_history(session, message.from_user.id)
    if not items:
        await message.answer("Истории уведомлений пока нет.")
        return
    for item in items:
        text = format_history_item(item)
        for offset in range(0, len(text), 4096):
            await message.answer(text[offset : offset + 4096], disable_notification=True)


@user_router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Уведомления\n"
        "/zones — выбрать зоны отключений\n"
        "/add_address — подобрать подписки по адресу\n"
        "/settings — настроить напоминания и тихие часы\n"
        "/history — посмотреть последние уведомления\n\n"
        "Личные данные\n"
        "/delete_me — удалить мои данные"
    )


@user_router.message(Command("delete_me"))
async def delete_me(message: Message, container: AppContainer) -> None:
    async with container.session_factory() as session:
        deleted = await repo.delete_user(session, message.from_user.id)
        await session.commit()
    container.delivery.wake()
    await message.answer("Ваши данные удалены." if deleted else "Данных для удаления не найдено.")


@admin_router.message(Command("admin"))
async def admin_panel(message: Message, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    async with container.session_factory() as session:
        overview = await admin_service.get_overview_stats(
            session,
            bot=container.bot,
            settings=container.settings,
        )
    text = _format_admin_overview(overview)
    admin_url = _admin_webapp_url(container.settings.miniapp_url)
    reply_markup = admin_panel_keyboard(admin_url) if admin_url and message.chat.type == ChatType.PRIVATE else None
    if not admin_url:
        text += (
            "\n\nДля открытия веб-админки внутри Telegram задайте MINIAPP_URL в .env "
            "(или откройте /admin/ в браузере по ADMIN_TOKEN)."
        )
    await message.answer(text, reply_markup=reply_markup)


@admin_router.message(Command("sync"))
async def sync(message: Message, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    result = await container.sync.sync(dry_run=False)
    await message.answer(_format_sync_result(result))


@admin_router.message(Command("sync_dry_run"))
async def sync_dry_run(message: Message, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    result = await container.sync.sync(dry_run=True)
    await message.answer(_format_sync_result(result))


@admin_router.message(Command("clarify"))
async def clarify(message: Message, command: CommandObject, state: FSMContext, container: AppContainer):
    if not _is_admin(container, message.from_user.id) or message.chat.type != ChatType.PRIVATE:
        return
    args = (command.args or "").split(maxsplit=2)
    if len(args) != 3 or args[1] not in ("unavailable", "cancelled"):
        await message.answer(
            "/clarify ID unavailable основание — проверил, график недоступен.\n"
            "/clarify ID cancelled основание — укажите официальное подтверждение отмены для места и времени."
        )
        return
    external_id, kind, basis = args
    async with container.session_factory() as session:
        entries = await review(session, container.delivery, external_id, kind)
    if not entries:
        await message.answer("Нет актуальных приостановленных работ для этого решения.")
        return
    proposals = {}
    for identity, segment, url, count in entries:
        token = token_hex(8)
        proposals[token] = dict(identity=identity, basis=basis, admin=message.from_user.id)
        await state.update_data(clarifications=proposals)
        label = "Официально подтверждаю отмену" if kind == "cancelled" else "Подтверждаю недоступность"
        interval = format_interval(segment.starts_at, segment.ends_at, segment.duration_text)
        prompt = (
            f"№{external_id} · {segment.event_date:%d.%m.%Y} · {interval} МСК\n{segment.raw_zone}\n"
            f"{validated_source_url(url) or 'Ссылка недоступна'}\nОснование — {basis}\nПолучателей — {count}"
        )
        for offset in range(0, len(prompt), 4096):
            await message.answer(prompt[offset : offset + 4096])
        button = InlineKeyboardButton(text=label, callback_data=f"clarify:{token}")
        await message.answer(
            "Отправить уточнение прежним получателям?", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]])
        )


@admin_router.callback_query(F.data.startswith("clarify:"))
async def confirm_clarification(callback: CallbackQuery, state: FSMContext, container: AppContainer):
    if not _is_admin(container, callback.from_user.id):
        return
    proposal = (await state.get_data()).get("clarifications", {}).get(callback.data.split(":")[1])
    if not proposal or proposal["admin"] != callback.from_user.id:
        await callback.answer("Повторите проверку карточки")
        return
    identity = proposal["identity"]
    async with container.session_factory.begin() as session:
        saved = await review(
            session, container.delivery, identity["external_id"], identity["kind"], confirmation=proposal
        )
    if saved:
        container.delivery.wake()
    await callback.answer("Уточнение сохранено" if saved else "Уже обработано или данные изменились")


@admin_router.message(Command("latest"))
async def latest(message: Message, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    async with container.session_factory() as session:
        outages = await repo.latest_outages(session)
    if not outages:
        await message.answer("Отключений пока нет.")
        return
    await message.answer(
        "Последние отключения:\n"
        + "\n".join(f"{item.event_date:%d.%m.%Y} {item.title} #{item.external_id}" for item in outages)
    )


@admin_router.message(Command("stats"))
async def stats(message: Message, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    async with container.session_factory() as session:
        overview = await admin_service.get_overview_stats(
            session,
            bot=container.bot,
            settings=container.settings,
        )
        report = await notification_report(session, container.delivery.now(), container.settings.lookahead_days)
    await message.answer(_format_admin_overview(overview) + "\n\n" + report)


@admin_router.message(Command("sources"))
async def sources(message: Message, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    async with container.session_factory() as session:
        check = await repo.last_source_check(session)
    if check is None:
        await message.answer("Проверок источника еще не было.")
        return
    last_success = f"{check.last_success_at:%d.%m.%Y %H:%M}" if check.last_success_at else "нет"
    status = "Данные получены" if check.status == "success" else "Не удалось получить данные"
    detail = f"\nПричина: {check.error_message}" if check.error_message else ""
    await message.answer(
        f"{status}\n"
        f"Проверка: {check.checked_at:%d.%m.%Y %H:%M}\n"
        f"Последняя успешная проверка: {last_success}\n"
        f"Ошибок подряд: {check.consecutive_errors}{detail}"
    )


@admin_router.message(Command("broadcast"))
async def broadcast_start(message: Message, state: FSMContext, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    await state.set_state(BroadcastFlow.waiting_for_text)
    await message.answer("Отправьте текст рассылки.")


@admin_router.message(BroadcastFlow.waiting_for_text, F.text, ~F.text.startswith("/"))
async def broadcast_preview(
    message: Message,
    state: FSMContext,
    container: AppContainer,
) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    text = (message.text or "").strip()
    if not text:
        await message.answer("Текст рассылки пустой.")
        return
    async with container.session_factory() as session:
        broadcast = await repo.create_broadcast(session, message.from_user.id, text)
        await session.commit()
    await state.clear()
    await message.answer(
        f"Предпросмотр рассылки #{broadcast.id}\n\n{text}",
        reply_markup=broadcast_confirm_keyboard(broadcast.id),
    )


@admin_router.callback_query(F.data.startswith("broadcast:cancel:"))
async def broadcast_cancel(callback: CallbackQuery, container: AppContainer) -> None:
    if not _is_admin(container, callback.from_user.id):
        return
    broadcast_id = int(callback.data.rsplit(":", 1)[1])
    async with container.session_factory() as session:
        broadcast = await session.get(Broadcast, broadcast_id, with_for_update=True)
        if broadcast and broadcast.status == "draft":
            broadcast.status = "cancelled"
        await session.commit()
    await callback.answer("Отменено")
    await callback.message.answer("Рассылка отменена.")


@admin_router.callback_query(F.data.startswith("broadcast:send:"))
async def broadcast_send(callback: CallbackQuery, container: AppContainer) -> None:
    if not _is_admin(container, callback.from_user.id):
        return
    broadcast_id = int(callback.data.rsplit(":", 1)[1])
    async with container.session_factory() as session:
        broadcast = await session.get(Broadcast, broadcast_id, with_for_update=True)
        if broadcast is None or broadcast.status != "draft":
            await callback.answer("Рассылка не найдена или уже обработана")
            return
        await enqueue_broadcast(session, broadcast, container.delivery.now())
    container.delivery.wake()
    await callback.answer("Рассылка запланирована")
    await callback.message.answer(f"Рассылка #{broadcast_id} поставлена в очередь.")


def _admin_webapp_url(miniapp_url: str | None) -> str | None:
    if not miniapp_url:
        return None
    parsed = urlsplit(miniapp_url)
    return urlunsplit((parsed.scheme, parsed.netloc, "/admin/", "", ""))


def _format_admin_overview(overview: dict) -> str:
    bot_info = overview["bot"]
    ch = overview["channel"]
    subs = overview["subscriptions"]
    notif = overview["notifications"]

    lines = ["Сводка проекта"]
    if ch["configured"] and ch["subscribers"] is not None:
        delta = f" ({ch['delta24h']:+d} за 24ч)" if ch.get("delta24h") is not None else ""
        lines.append(f"Канал: {ch['subscribers']} подписчиков{delta}")
    elif ch["configured"]:
        lines.append(f"Канал: ошибка ({ch.get('error') or 'нет доступа'})")
    else:
        lines.append("Канал: не настроен (укажите CHANNEL_ID в .env)")

    lines.append(
        f"Бот: {bot_info['totalUsers']} всего · {bot_info['activeUsers']} активных · +{bot_info['newLast7d']} за 7д"
    )
    lines.append(
        f"Подписки на зоны: {bot_info['subscribedUsers']} чел. ({subs['totalSubscriptions']} подписок)"
    )
    by_kind = [item for item in subs.get("byKind", []) if item.get("count")]
    if by_kind:
        lines.append("По типам: " + " · ".join(f"{item['label']}: {item['count']}" for item in by_kind))
    lines.append(
        f"Несколько районов (2+): {subs['multiZoneUsers']} чел. ({subs['multiZoneSharePct']}% от подписчиков)"
    )
    lines.append(f"Уведомлений: {notif['total']} всего · {notif['last7d']} за 7д")

    top_zones = subs.get("topZones", [])[:5]
    if top_zones:
        lines.append("")
        lines.append("Топ районов/зон:")
        for idx, z in enumerate(top_zones, 1):
            lines.append(f"{idx}. {z['name']} — {z['subscribers']} ({z['sharePct']}%)")
    return "\n".join(lines)


def _format_sync_result(result) -> str:
    if result.error:
        return f"Не удалось получить данные источника.\n{result.error}"
    heading = "Проверка без отправки завершена" if result.dry_run else "Синхронизация завершена"
    metrics = result.metrics
    summary = "Результаты доставки доступны в статистике."
    if result.dry_run:
        summary = (
            f"Получателей: {metrics['recipients']}, готово: {metrics['ready']}, отложено: {metrics['deferred']}\n"
            f"Пропущено: {metrics['skipped']}\n"
            f"{metrics['elapsed_ms']} мс, снимок {metrics['snapshot_bytes']} байт"
        )
    return (
        f"{heading}\n"
        f"Объявлений: {result.events_found}\n"
        f"Участков отключений: {result.segments_found}\n"
        f"{summary}"
    )


async def _load_zone_catalog(container: AppContainer) -> ZoneCatalog:
    async with container.session_factory() as session:
        return await repo.get_available_zone_catalog(session)


def _filtered_zone_entries(
    catalog: ZoneCatalog,
    *,
    kind: str,
    search_query: str | None,
) -> tuple[ZoneCatalogEntry, ...]:
    if search_query:
        return catalog.search(search_query, kind=kind).entries
    return catalog.filter_by_kind(kind)


async def _show_zone_catalog(message: Message, state: FSMContext, container: AppContainer) -> None:
    catalog = await _load_zone_catalog(container)
    if not catalog.entries:
        await state.clear()
        await message.answer(
            "В сохранённых публикациях пока нет зон для выбора. Попробуйте /zones после следующей синхронизации."
        )
        return
    await state.set_state(ZoneSubscription.waiting_for_selection)
    await state.update_data(
        zone_kind="all",
        zone_page=0,
        zone_search_query=None,
    )
    await message.answer(
        "Выберите район, населённый пункт или улицу Грозного для уведомлений. "
        "Используйте фильтры или поиск ниже — если рядом указана дата, зона недавно встречалась в объявлениях.",
        reply_markup=zone_catalog_keyboard(catalog.entries, page=0),
    )


def format_zone_example(entry: ZoneCatalogEntry, *, status: str = "") -> str:
    example = entry.example
    if example is None:
        note = (
            "Уведомления придут при упоминании этой улицы или полном отключении её района."
            if entry.kind == "street"
            else (
                "Зона добавлена из справочника. Как только Чеченэнерго опубликует "
                "отключение по ней, я пришлю уведомление."
            )
        )
        return f"{status}\n\n{note}" if status else note
    interval = format_interval(example.starts_at, example.ends_at, example.duration_text)
    body = (
        "Недавний пример исходной формулировки Чеченэнерго:\n"
        f"{example.event_date:%d.%m.%Y}, {interval}\n"
        f"{example.raw_zone}"
    )
    return source_excerpt(
        f"{status}\n\n{body}" if status else body,
        "Пример показывает только формулировку публикации и не подтверждает "
        "территориальную связь адреса с зоной.",
    )
