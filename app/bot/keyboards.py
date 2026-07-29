from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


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


def zone_catalog_keyboard(zone_names: list[str], page: int, page_size: int = 8) -> InlineKeyboardMarkup:
    start = page * page_size
    visible = zone_names[start : start + page_size]
    rows = [
        [InlineKeyboardButton(text=f"Подписаться: {name}", callback_data=f"zone:add:{index}")]
        for index, name in enumerate(visible, start=start)
    ]
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton(text="← Назад", callback_data=f"zone:page:{page - 1}"))
    if start + page_size < len(zone_names):
        navigation.append(InlineKeyboardButton(text="Далее →", callback_data=f"zone:page:{page + 1}"))
    if navigation:
        rows.append(navigation)
    rows.append([InlineKeyboardButton(text="Готово", callback_data="zone:done")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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
