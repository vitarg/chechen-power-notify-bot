from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode

import pytest
from aiogram.enums import ChatType
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import create_engine

from app.admin import service as admin_service
from app.admin.logging_hub import AdminLogHub
from app.bot.handlers import admin_panel
from app.config import Settings
from app.db.models import User, UserZoneSubscription
from app.miniapp.web import MOSCOW, create_app
from app.services.container import AppContainer

BOT_TOKEN = "123456:test-admin-token"
ADMIN_ID = 777001
USER_ID = 888002


def make_settings(**overrides) -> Settings:
    base = {
        "BOT_TOKEN": BOT_TOKEN,
        "DATABASE_URL": "postgresql+asyncpg://u:p@127.0.0.1:5432/db",
        "ADMIN_IDS": [ADMIN_ID],
        "ADMIN_TOKEN": "super-secret-admin-key",
        "CHANNEL_ID": "@chechen_power_channel",
        "MINIAPP_URL": "https://power.example.org/miniapp/",
    }
    base.update(overrides)
    return Settings(**base)


def make_tma_header(user_id: int, first_name: str = "Admin") -> dict[str, str]:
    auth_date = str(int(datetime.now(MOSCOW).timestamp()))
    user_json = json.dumps({"id": user_id, "first_name": first_name, "username": "owner"})
    params = {"auth_date": auth_date, "user": user_json}
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    sig = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    init_data = urlencode({**params, "hash": sig})
    return {"Authorization": f"tma {init_data}"}


@pytest.fixture
def fake_session_factory():
    session = AsyncMock()
    cm = AsyncMock()
    cm.__aenter__.return_value = session
    cm.__aexit__.return_value = False
    factory = Mock(return_value=cm)
    return factory, session


@pytest.mark.asyncio
async def test_admin_auth_modes_and_static_assets(fake_session_factory):
    factory, _ = fake_session_factory
    settings = make_settings()
    bot = AsyncMock()
    log_hub = AdminLogHub(settings=settings, session_factory=None, bot=bot)
    container = AppContainer(settings=settings, session_factory=factory, bot=bot, log_hub=log_hub)
    app = create_app(factory, container=container)

    async with TestClient(TestServer(app)) as client:
        # Без авторизации
        assert (await client.get("/admin/api/me")).status == 401
        # Неверный токен
        assert (await client.get("/admin/api/me", headers={"Authorization": "Bearer wrong"})).status == 401
        # Верный Bearer-токен
        resp = await client.get("/admin/api/me", headers={"Authorization": "Bearer super-secret-admin-key"})
        assert resp.status == 200
        body = await resp.json()
        assert body["authMode"] == "token"

        # TMA от обычного пользователя -> 403
        resp_user = await client.get("/admin/api/me", headers=make_tma_header(USER_ID, "User"))
        assert resp_user.status == 403

        # TMA от админа -> 200
        resp_admin = await client.get("/admin/api/me", headers=make_tma_header(ADMIN_ID, "Mansur"))
        assert resp_admin.status == 200
        body_admin = await resp_admin.json()
        assert body_admin["authMode"] == "tma"
        assert body_admin["telegramId"] == ADMIN_ID
        assert body_admin["miniappPath"] == "/miniapp/"

        # Статика админки
        html = await client.get("/admin/")
        assert html.status == 200
        assert "Панель управления" in await html.text()
        assert (await client.get("/admin/admin.css")).status == 200
        assert (await client.get("/admin/admin.js")).status == 200


async def test_admin_returns_to_the_launch_path_on_the_same_host(fake_session_factory):
    factory, _ = fake_session_factory
    settings = make_settings(MINIAPP_URL="https://net-sveta.ru/")
    container = AppContainer(settings=settings, session_factory=factory, bot=AsyncMock())
    async with TestClient(TestServer(create_app(factory, container=container))) as client:
        for host, path in [("net-sveta.ru", "/"), ("127.0.0.1:8080", "/miniapp/")]:
            headers = {"Host": host, **make_tma_header(ADMIN_ID)}
            response = await client.get("/admin/api/me", headers=headers)
            assert response.status == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert (await response.json())["miniappPath"] == path


def test_users_by_start_source_counts_active_users_with_zones_once():
    with create_engine("sqlite://").connect() as connection:
        User.__table__.create(connection)
        UserZoneSubscription.__table__.create(connection)
        connection.execute(User.__table__.insert(), [
            {"id": 1, "telegram_id": 101, "start_source": "site", "is_active": True},
            {"id": 2, "telegram_id": 102, "start_source": "site", "is_active": True},
            {"id": 3, "telegram_id": 103, "start_source": "site", "is_active": False},
            {"id": 4, "telegram_id": 104, "start_source": None, "is_active": True},
            {"id": 5, "telegram_id": 105, "start_source": "", "is_active": False},
            {"id": 6, "telegram_id": 106, "start_source": "channel", "is_active": True},
            {"id": 7, "telegram_id": 107, "start_source": "share", "is_active": True},
        ])
        connection.execute(UserZoneSubscription.__table__.insert(), [
            {"user_id": 1, "display_name": "Аргун", "normalized_name": "аргун"},
            {"user_id": 1, "display_name": "Грозный", "normalized_name": "грозный"},
            {"user_id": 3, "display_name": "Аргун", "normalized_name": "аргун"},
            {"user_id": 4, "display_name": "Аргун", "normalized_name": "аргун"},
            {"user_id": 7, "display_name": "Аргун", "normalized_name": "аргун"},
        ])

        rows = connection.execute(admin_service.users_by_start_source_query()).mappings().all()

    assert rows == [
        {"source": "site", "total": 3, "active": 2, "activeWithZones": 1},
        {"source": None, "total": 2, "active": 1, "activeWithZones": 1},
        {"source": "channel", "total": 1, "active": 1, "activeWithZones": 0},
        {"source": "share", "total": 1, "active": 1, "activeWithZones": 1},
    ]


@pytest.mark.asyncio
async def test_overview_stats_calculates_channel_popular_zones_and_multi_zone_users():
    admin_service.clear_channel_cache()
    settings = make_settings()
    now = datetime.now(settings.tz)

    def make_sub(display_name: str, normalized_name: str):
        return SimpleNamespace(display_name=display_name, normalized_name=normalized_name)

    def make_user(uid: int, *, active: bool = True, created_at=None, subs=None, addrs=None):
        return SimpleNamespace(
            id=uid,
            telegram_id=1000 + uid,
            first_name=f"User{uid}",
            username=f"user{uid}",
            is_active=active,
            created_at=created_at or now,
            updated_at=now,
            zone_subscriptions=subs or [],
            addresses=addrs or [],
        )

    users = [
        # 0 зон
        make_user(1, created_at=now - timedelta(days=40)),
        # 1 зона: Ахматовский
        make_user(2, created_at=now - timedelta(days=2), subs=[make_sub("Ахматовский район", "ахматовский район")]),
        # 2 зоны: Ахматовский + Байсангуровский
        make_user(
            3,
            created_at=now - timedelta(hours=3),
            subs=[
                make_sub("Ахматовский район", "ахматовский район"),
                make_sub("Байсангуровский район", "байсангуровский район"),
            ],
            addrs=[SimpleNamespace(id=1)],
        ),
        # 3 зоны: Ахматовский + Байсангуровский + г. Аргун (неактивный)
        make_user(
            4,
            active=False,
            created_at=now - timedelta(days=10),
            subs=[
                make_sub("Ахматовский район", "ахматовский район"),
                make_sub("Байсангуровский район", "байсангуровский район"),
                make_sub("г. Аргун", "аргун"),
            ],
        ),
    ]

    snap_24h = SimpleNamespace(channel_subscribers=1450)
    snap_7d = SimpleNamespace(channel_subscribers=1300)
    last_check = SimpleNamespace(
        status="success",
        checked_at=now,
        last_success_at=now,
        consecutive_errors=0,
        error_message=None,
    )

    session = AsyncMock()
    session.scalars = AsyncMock(return_value=users)
    session.scalar = AsyncMock(
        side_effect=[
            42,       # total_notifications
            5,        # notifications_24h
            18,       # notifications_7d
            12,       # outages_total
            35,       # active_segments
            last_check,  # repo.last_source_check
            snap_24h, # snap_24h
            snap_7d,  # snap_7d
        ]
    )
    exec_result = Mock()
    exec_result.all.return_value = [("initial", 20), ("reminder", 22)]
    source_result = Mock()
    source_result.mappings.return_value = []
    session.execute = AsyncMock(side_effect=[source_result, exec_result])

    bot = AsyncMock()
    bot.get_chat_member_count = AsyncMock(return_value=1500)
    bot.get_chat = AsyncMock(return_value=SimpleNamespace(title="Отключения ЧР", username="chechen_power_channel"))

    overview = await admin_service.get_overview_stats(session, bot=bot, settings=settings)

    assert overview["bot"]["totalUsers"] == 4
    assert overview["bot"]["activeUsers"] == 3
    assert overview["bot"]["inactiveUsers"] == 1
    assert overview["bot"]["subscribedUsers"] == 3
    assert overview["bot"]["withoutSubscriptions"] == 1
    assert overview["bot"]["newLast24h"] == 1
    assert overview["bot"]["newLast7d"] == 2

    assert overview["channel"]["subscribers"] == 1500
    assert overview["channel"]["delta24h"] == 50
    assert overview["channel"]["delta7d"] == 200
    assert overview["channel"]["title"] == "Отключения ЧР"

    subs = overview["subscriptions"]
    assert subs["totalSubscriptions"] == 6
    assert subs["multiZoneUsers"] == 2
    assert subs["multiZoneSharePct"] == 66.7
    assert subs["topZones"][0]["name"] == "Ахматовский район"
    assert subs["topZones"][0]["subscribers"] == 3
    assert subs["popularPairs"][0]["users"] == 2

    dist = {item["bucket"]: item["count"] for item in subs["distribution"]}
    assert dist == {"0": 1, "1": 1, "2": 1, "3": 1, "4+": 0}

    by_kind = {item["kind"]: item for item in subs["byKind"]}
    assert by_kind["settlement"]["count"] == 1
    assert by_kind["settlement"]["users"] == 1
    assert by_kind["zone"]["count"] == 5
    assert by_kind["district"]["count"] == 0
    assert by_kind["street"]["count"] == 0


@pytest.mark.asyncio
async def test_unmatched_segments_identifies_only_unrecognized_notices(fake_session_factory):
    from datetime import date
    from datetime import time as dt_time

    factory, session = fake_session_factory
    settings = make_settings()
    bot = AsyncMock()
    container = AppContainer(settings=settings, session_factory=factory, bot=bot)
    app = create_app(factory, container=container)

    recognized_district = SimpleNamespace(
        id=1,
        event_date=date(2026, 12, 3),
        starts_at=dt_time(9, 0),
        ends_at=dt_time(16, 0),
        duration_text=None,
        raw_zone="Весь Веденский район",
        locality=None,
        landmarks=[],
    )
    recognized_street = SimpleNamespace(
        id=2,
        event_date=date(2026, 12, 3),
        starts_at=dt_time(9, 0),
        ends_at=dt_time(16, 0),
        duration_text=None,
        raw_zone="Ахматовский район: ул. Попова",
        locality="грозный",
        landmarks=[],
    )
    unmatched = SimpleNamespace(
        id=3,
        event_date=date(2026, 12, 3),
        starts_at=dt_time(10, 0),
        ends_at=None,
        duration_text="1,5–2 часа",
        raw_zone="Отдельные объекты ПС-110 кВ Новая",
        locality=None,
        landmarks=[],
    )

    result = admin_service.find_unmatched_segments([recognized_district, recognized_street, unmatched])
    assert result["scanned"] == 3
    assert result["unmatchedCount"] == 1
    assert [item["id"] for item in result["items"]] == [3]
    assert result["items"][0]["durationText"] == "1,5–2 часа"

    session.scalars = AsyncMock(return_value=[recognized_district, unmatched])
    async with TestClient(TestServer(app)) as client:
        resp = await client.get(
            "/admin/api/unmatched-segments?limit=10",
            headers={"Authorization": "Bearer super-secret-admin-key"},
        )
        assert resp.status == 200
        body = await resp.json()
        assert body["scanned"] == 2
        assert body["unmatchedCount"] == 1
        assert body["items"][0]["rawZone"] == "Отдельные объекты ПС-110 кВ Новая"


@pytest.mark.parametrize("neighbors", ["ул. Шефская", "ул. Шефская, ул. Бородина, ул. Гикало"])
def test_street_report_does_not_infer_district_from_one_street_or_conflicting_streets(neighbors):
    rows = [(datetime.now(MOSCOW).date(), f"Грозный: ул. Вахи Алиева, {neighbors}", "")]
    report = admin_service.unmatched_streets(rows)
    item = next(row for row in report if row["name"] == "ул. Вахи Алиева")
    assert item["district"] is None and item["suggestion"] is None


@pytest.mark.asyncio
async def test_street_report_is_admin_only_and_counts_unmapped_names_in_recognized_notices(fake_session_factory):
    from pathlib import Path

    factory, session = fake_session_factory
    container = AppContainer(settings=make_settings(), session_factory=factory, bot=AsyncMock())
    app = create_app(factory, container=container)
    today = datetime.now(MOSCOW).date()
    title = (Path(__file__).parents[1] / "fixtures/chechenenergo_2026_12_14.txt").read_text()
    url = "https://chechenenergo.ru/event/ogranicheniya-14-12-2026/"
    session.execute.return_value = [
        (today, title, url),
        (today - timedelta(days=1), "Грозный: ул. Халапова, ул. Халапова, пер. Халапова", "javascript:void(0)"),
        (today - timedelta(days=2), "Гудермес: ул. Халапова", url),
    ]
    path = "/admin/api/unmatched-streets"
    headers = make_tma_header(ADMIN_ID)
    async with TestClient(TestServer(app)) as client:
        assert (await client.get(path)).status == 401
        assert (await client.get(path, headers=make_tma_header(USER_ID))).status == 403
        assert (await client.get(path + "?days=999", headers=headers)).status == 400
        session.execute.assert_not_called()
        response = await client.get(path + "?days=90", headers=headers)
        assert response.status == 200 and response.headers["Cache-Control"] == "no-store"
        data = await response.json()
        assert data["scanned"] == 3 and data["days"] == 90
        names = {item["name"]: item for item in data["items"]}
        assert set(names) == {"ул. Вахи Алиева", "ул. Халапова", "пер. Халапова"}
        assert names["ул. Халапова"]["count"] == 1
        assert names["ул. Халапова"]["sourceUrl"] is None
        assert names["ул. Халапова"]["lastDate"] == (today - timedelta(days=1)).isoformat()
        assert "Халаповых" in names["ул. Халапова"]["suggestion"]
        assert names["пер. Халапова"]["sourceUrl"] is None
        assert names["пер. Халапова"]["suggestion"] is None
        assert "Висаитовский" in names["ул. Вахи Алиева"]["suggestion"]
        assert not names["ул. Вахи Алиева"]["district"]
        assert "район" in names["ул. Вахи Алиева"]["reason"]
        assert "предполагаемый участок" in names["ул. Вахи Алиева"]["reason"]
        assert names["ул. Вахи Алиева"]["sourceUrl"] == url
        session.execute.return_value = []
        assert (await (await client.get(path, headers=headers)).json())["items"] == []
        session.execute.side_effect = OSError("db offline")
        assert (await client.get(path, headers=headers)).status == 503


@pytest.mark.asyncio
async def test_polling_timeout_alerts_are_limited_to_once_per_hour(monkeypatch):
    clock = Mock(return_value=0)
    monkeypatch.setattr("app.admin.logging_hub.time", SimpleNamespace(monotonic=clock))
    bot = AsyncMock()
    hub = AdminLogHub(settings=make_settings(ADMIN_LOG_CHAT_ID=-100999888), bot=bot)
    timeout = "Failed to fetch updates - TelegramNetworkError: HTTP Client says - Request timeout error"

    async def report(seconds, message):
        clock.return_value = seconds
        hub.push_from_logging(logging.LogRecord("aiogram.dispatcher", logging.ERROR, __file__, 1, message, (), None))
        await asyncio.sleep(0)

    await report(0, timeout)
    await report(162, timeout)
    assert bot.send_message.await_count == 1
    assert len(hub.recent_memory_logs()) == 2
    await report(163, "Failed to fetch updates - TelegramConflictError")
    assert bot.send_message.await_count == 2
    bot.send_message.side_effect = TimeoutError
    await report(3600, timeout)
    assert bot.send_message.await_count == 3
    bot.send_message.side_effect = None
    await report(3762, timeout)
    assert bot.send_message.await_count == 4


@pytest.mark.asyncio
async def test_log_hub_captures_logs_and_sends_telegram_alerts_with_dedup():
    settings = make_settings(ADMIN_LOG_CHAT_ID=-100999888)
    bot = AsyncMock()
    hub = AdminLogHub(settings=settings, session_factory=None, bot=bot)

    await hub.record_event("INFO", "bot", "Новый пользователь", notify_telegram=True)
    # Дубль того же сообщения в пределах 60 сек не должен спамить в Telegram
    await hub.record_event("INFO", "bot", "Новый пользователь", notify_telegram=True)
    assert bot.send_message.await_count == 1
    assert bot.send_message.await_args.args[0] == -100999888

    # Проверка фильтрации memory-буфера
    record = logging.LogRecord("app.services.sync", logging.WARNING, __file__, 1, "Медленный ответ источника", (), None)
    hub.push_from_logging(record)
    warnings_only = hub.recent_memory_logs(level="WARNING")
    assert len(warnings_only) == 1
    assert warnings_only[0]["category"] == "sync"

    sent = await hub.send_test_alert()
    assert sent == 1
    assert bot.send_message.await_count == 2


@pytest.mark.asyncio
async def test_admin_command_in_bot_sends_webapp_button_only_to_admin(fake_session_factory, monkeypatch):
    factory, _ = fake_session_factory
    settings = make_settings()
    bot = AsyncMock()
    container = AppContainer(settings=settings, session_factory=factory, bot=bot)

    sample_overview = {
        "bot": {"totalUsers": 10, "activeUsers": 9, "newLast7d": 3, "subscribedUsers": 7},
        "channel": {"configured": True, "subscribers": 500, "delta24h": 12, "error": None},
        "subscriptions": {
            "totalSubscriptions": 14,
            "multiZoneUsers": 4,
            "multiZoneSharePct": 57.1,
            "topZones": [{"name": "Ахматовский район", "subscribers": 5, "sharePct": 71.4}],
        },
        "notifications": {"total": 100, "last7d": 20},
    }
    monkeypatch.setattr(admin_service, "get_overview_stats", AsyncMock(return_value=sample_overview))

    # Не-админ не получает ответ
    msg_user = AsyncMock()
    msg_user.from_user = SimpleNamespace(id=USER_ID)
    msg_user.chat = SimpleNamespace(type=ChatType.PRIVATE)
    await admin_panel(msg_user, container)
    msg_user.answer.assert_not_awaited()

    # Админ получает сводку + кнопку WebApp на /admin/
    msg_admin = AsyncMock()
    msg_admin.from_user = SimpleNamespace(id=ADMIN_ID)
    msg_admin.chat = SimpleNamespace(type=ChatType.PRIVATE)
    await admin_panel(msg_admin, container)
    msg_admin.answer.assert_awaited_once()
    text = msg_admin.answer.await_args.args[0]
    markup = msg_admin.answer.await_args.kwargs["reply_markup"]
    assert "Канал: 500 подписчиков (+12 за 24ч)" in text
    assert "Несколько районов (2+): 4 чел." in text
    assert markup.inline_keyboard[0][0].web_app.url == "https://power.example.org/admin/"
