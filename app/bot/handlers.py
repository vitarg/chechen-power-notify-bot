from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

from aiogram import Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.admin import service as admin_service
from app.admin.logging_hub import AdminLogHub
from app.bot.keyboards import (
    address_confirm_keyboard,
    addresses_keyboard,
    admin_panel_keyboard,
    broadcast_confirm_keyboard,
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
from app.domain import AddressConfidence
from app.matching.address import parse_user_address
from app.services.container import AppContainer
from app.services.messages import format_address_confirmation, format_history_item, format_interval, source_excerpt
from app.services.sync import SyncService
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
async def start(message: Message, state: FSMContext, container: AppContainer) -> None:
    is_new_user = False
    async with container.session_factory() as session:
        existing = await repo.get_user_by_telegram_id(session, message.from_user.id)
        is_new_user = existing is None
        await repo.upsert_user(
            session,
            telegram_id=message.from_user.id,
            first_name=message.from_user.first_name,
            username=message.from_user.username,
        )
        await session.commit()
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


@user_router.message(Command("add_address"))
async def add_address(message: Message, state: FSMContext) -> None:
    await state.set_state(AddAddress.waiting_for_title)
    await message.answer(
        "Как назвать адрес? Например: Дом, Работа, Родители.\n\n"
        "Адрес сохранится как личная заметка. Уведомления настраиваются отдельно через /zones."
    )


@user_router.message(AddAddress.waiting_for_title, F.text, ~F.text.startswith("/"))
async def address_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title:
        await message.answer("Введите короткое название адреса.")
        return
    await state.update_data(address_title=title[:80])
    await state.set_state(AddAddress.waiting_for_address)
    await message.answer("Теперь отправьте адрес свободным текстом. Например: Грозный, ул. Мира")


@user_router.message(AddAddress.waiting_for_address, F.text, ~F.text.startswith("/"))
async def address_text(message: Message, state: FSMContext) -> None:
    raw_text = (message.text or "").strip()
    if not raw_text:
        await message.answer("Введите адрес текстом.")
        return
    parsed = parse_user_address(raw_text)
    await state.update_data(
        raw_text=raw_text,
        locality=parsed.locality,
        street=parsed.street,
        district=parsed.district,
        confidence=parsed.confidence.value,
    )
    await state.set_state(AddAddress.waiting_for_confirmation)
    await message.answer(
        format_address_confirmation(
            None,
            raw_text,
            {
                "locality": parsed.locality,
                "street": parsed.street,
                "confidence": parsed.confidence.value,
            },
        ),
        reply_markup=address_confirm_keyboard(),
    )


@user_router.callback_query(AddAddress.waiting_for_confirmation, F.data == "address:retry")
async def retry_address(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddAddress.waiting_for_address)
    await callback.message.answer("Хорошо, отправьте адрес заново.")
    await callback.answer()


@user_router.callback_query(AddAddress.waiting_for_confirmation, F.data == "address:confirm")
async def confirm_address(
    callback: CallbackQuery,
    state: FSMContext,
    container: AppContainer,
) -> None:
    data = await state.get_data()
    async with container.session_factory() as session:
        user = await repo.upsert_user(
            session,
            telegram_id=callback.from_user.id,
            first_name=callback.from_user.first_name,
            username=callback.from_user.username,
        )
        address = await repo.add_user_address(
            session,
            user=user,
            title=data["address_title"],
            raw_text=data["raw_text"],
        )
        await session.commit()
    await state.clear()
    await callback.message.answer(
        f"Адрес сохранен: {address.title}\n\n"
        "Теперь выберите зоны из формулировок Чеченэнерго. Я буду уведомлять "
        "только при точном упоминании выбранной зоны, без предположений по адресу."
    )
    await _show_zone_catalog(callback.message, state, container)
    await callback.answer()


@user_router.message(Command("addresses"))
async def addresses(message: Message, container: AppContainer) -> None:
    async with container.session_factory() as session:
        items = await repo.list_user_addresses(session, message.from_user.id)
    if not items:
        await message.answer("Адресов пока нет. Добавьте первый через /add_address.")
        return
    lines = ["Ваши адреса:"]
    accuracy = {AddressConfidence.HIGH: "высокая", AddressConfidence.MEDIUM: "средняя", AddressConfidence.LOW: "низкая"}
    for item in items:
        lines.append(f"#{item.id} {item.title}: {item.raw_text}\nТочность распознавания: {accuracy[item.confidence]}")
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
        )
        _subscription, created = await repo.add_user_zone_subscription(
            session,
            user=user,
            display_name=entry.display_name,
            normalized_name=entry.normalized_name,
        )
        await session.commit()
    if created:
        if (hub := _get_log_hub(container)) is not None:
            await hub.record_event(
                "INFO",
                "bot",
                f"Подписка на зону «{entry.display_name}» (бот) · ID {callback.from_user.id}",
                details={"telegram_id": callback.from_user.id, "zone": entry.display_name},
            )
        sent = await SyncService(
            settings=container.settings,
            session_factory=container.session_factory,
            bot=container.bot,
            log_hub=_get_log_hub(container),
        ).notify_known_segments_for_user(callback.from_user.id)
        suffix = f" Уже известных уведомлений: {sent}." if sent else ""
        status = f"Подписка добавлена: {entry.display_name}.{suffix}"
    else:
        status = f"Подписка на «{entry.display_name}» уже есть."
    await callback.message.answer(format_zone_example(entry, status=status))
    await callback.answer()


@user_router.callback_query(ZoneSubscription.waiting_for_selection, F.data == "zone:done")
async def finish_zone_selection(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.message.answer("Настройка зон завершена. Изменить их можно командой /zones.")
    await callback.answer()


@user_router.callback_query(F.data.startswith("zone:mode:"))
async def toggle_zone_district_mode(callback: CallbackQuery, container: AppContainer) -> None:
    subscription_id = int(callback.data.rsplit(":", 1)[1])
    async with container.session_factory() as session:
        toggled = await repo.toggle_user_district_subscription_mode(session, callback.from_user.id, subscription_id)
        if toggled is None:
            await callback.answer("Подписка на район не найдена", show_alert=True)
            return
        _subscription, next_mode, broadened = toggled
        await session.commit()
        subscriptions = await repo.list_user_zone_subscriptions(session, callback.from_user.id)
    if broadened:
        await SyncService(
            settings=container.settings,
            session_factory=container.session_factory,
            bot=container.bot,
            log_hub=_get_log_hub(container),
        ).notify_known_segments_for_user(callback.from_user.id)
    label = "только весь район" if next_mode == "full" else "все упоминания района"
    await callback.message.edit_text(
        _format_user_zones_text(subscriptions),
        reply_markup=zone_subscriptions_keyboard(subscriptions),
    )
    await callback.answer(f"Режим: {label}")


@user_router.callback_query(F.data.startswith("zone:delete:"))
async def delete_zone_subscription(callback: CallbackQuery, container: AppContainer) -> None:
    subscription_id = int(callback.data.rsplit(":", 1)[1])
    async with container.session_factory() as session:
        deleted = await repo.delete_user_zone_subscription(session, callback.from_user.id, subscription_id)
        await session.commit()
    await callback.answer("Удалено" if deleted else "Подписка не найдена")
    await callback.message.answer("Подписка отменена." if deleted else "Подписка не найдена.")


@user_router.callback_query(F.data.startswith("address:delete:"))
async def delete_address(callback: CallbackQuery, container: AppContainer) -> None:
    address_id = int(callback.data.rsplit(":", 1)[1])
    async with container.session_factory() as session:
        deleted = await repo.delete_user_address(session, callback.from_user.id, address_id)
        await session.commit()
    await callback.answer("Удалено" if deleted else "Адрес не найден")
    await callback.message.answer("Адрес удален." if deleted else "Адрес не найден.")


@user_router.message(Command("history"))
async def history(message: Message, container: AppContainer) -> None:
    async with container.session_factory() as session:
        items = await repo.user_history(session, message.from_user.id)
    if not items:
        await message.answer("Истории уведомлений пока нет.")
        return
    await message.answer("Последние уведомления:\n\n" + "\n\n".join(format_history_item(item) for item in items))


@user_router.message(Command("help"))
async def help_command(message: Message) -> None:
    await message.answer(
        "Уведомления\n"
        "/zones — выбрать зоны отключений\n"
        "/history — посмотреть последние уведомления\n\n"
        "Личные данные\n"
        "/addresses — посмотреть сохранённые адреса\n"
        "/add_address — добавить адрес\n"
        "/delete_me — удалить мои данные"
    )


@user_router.message(Command("delete_me"))
async def delete_me(message: Message, container: AppContainer) -> None:
    async with container.session_factory() as session:
        deleted = await repo.delete_user(session, message.from_user.id)
        await session.commit()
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
    reply_markup = (
        admin_panel_keyboard(admin_url)
        if admin_url and message.chat.type == ChatType.PRIVATE
        else None
    )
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
    result = await SyncService(
        settings=container.settings,
        session_factory=container.session_factory,
        bot=container.bot,
        log_hub=container.log_hub,
    ).sync(dry_run=False)
    await message.answer(_format_sync_result(result))


@admin_router.message(Command("sync_dry_run"))
async def sync_dry_run(message: Message, container: AppContainer) -> None:
    if not _is_admin(container, message.from_user.id):
        return
    result = await SyncService(
        settings=container.settings,
        session_factory=container.session_factory,
        bot=container.bot,
        log_hub=container.log_hub,
    ).sync(dry_run=True)
    await message.answer(_format_sync_result(result))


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
    await message.answer(_format_admin_overview(overview))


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
        broadcast = await session.get(Broadcast, broadcast_id)
        if broadcast:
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
        broadcast = await session.get(Broadcast, broadcast_id)
        if broadcast is None or broadcast.status != "draft":
            await callback.answer("Рассылка не найдена или уже обработана")
            return
        users = await repo.get_all_active_users(session)
        sent = 0
        failed = 0
        for user in users:
            try:
                await container.bot.send_message(user.telegram_id, broadcast.text)
                sent += 1
            except TelegramForbiddenError:
                user.is_active = False
                failed += 1
            except TelegramAPIError:
                failed += 1
        broadcast.status = "sent"
        broadcast.sent_count = sent
        await session.commit()
    if (hub := _get_log_hub(container)) is not None:
        await hub.record_event(
            "INFO",
            "broadcast",
            f"Рассылка #{broadcast_id} (из бота): доставлено {sent}, ошибок {failed}.",
        )
    await callback.answer("Отправлено")
    suffix = f", ошибок: {failed}" if failed else ""
    await callback.message.answer(f"Рассылка отправлена. Получателей: {sent}{suffix}")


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
    count_label = "Возможных уведомлений" if result.dry_run else "Отправлено уведомлений"
    return (
        f"{heading}\n"
        f"Объявлений: {result.events_found}\n"
        f"Участков отключений: {result.segments_found}\n"
        f"{count_label}: {result.notifications_sent}"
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
