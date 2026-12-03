from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class AddAddress(StatesGroup):
    waiting_for_address = State()


class ZoneSubscription(StatesGroup):
    waiting_for_selection = State()
    waiting_for_search = State()


class BroadcastFlow(StatesGroup):
    waiting_for_text = State()
