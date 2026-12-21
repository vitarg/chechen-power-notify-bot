"""Exercise the production poll, database journal and worker with a fake Telegram transport."""

import asyncio
import os
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramServerError
from sqlalchemy import DateTime, event, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CreateSchema, DropSchema

from app.config import Settings
from app.db import repositories as repo
from app.db.models import Base, NotificationLog, SourceCheck, User, UserZoneSubscription
from app.db.session import create_session_factory
from app.services import sync
from app.services.clarifications import review
from app.services.container import AppContainer
from app.services.delivery import DeliveryService, enqueue_broadcast
from app.sources.chechenenergo import parse_event_payload

NOW = datetime(2026, 12, 4, 8, tzinfo=ZoneInfo("Europe/Moscow"))


def notice(hour=9, external_id=1, day=4, place="Веденский"):
    return parse_event_payload(
        {
            "id": external_id,
            "start_date": f"2026-12-{day:02d}",
            "description": f"с {hour:02d}:00 до 16:00 Весь {place} район",
        }
    )


@compiles(JSONB, "sqlite")
def jsonb_sqlite(*args, **kwargs):
    return "JSON"


def restore_timezone(obj, context):
    for col in obj.__table__.columns:
        if isinstance(col.type, DateTime) and (value := getattr(obj, col.name)) and value.tzinfo is None:
            setattr(obj, col.name, value.replace(tzinfo=NOW.tzinfo))


@pytest.fixture
async def app(monkeypatch, tmp_path):
    postgres = os.environ.get("TEST_DATABASE_URL")
    factory = create_session_factory(postgres or f"sqlite+aiosqlite:///{tmp_path}/journal.db")
    engine = factory.kw["bind"]
    schema = "test_" + uuid4().hex
    if postgres:
        async with engine.begin() as conn:
            await conn.execute(CreateSchema(schema))
        engine = engine.execution_options(schema_translate_map={None: schema})
        factory.configure(bind=engine)
    else:
        event.listen(Base, "load", restore_timezone, propagate=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    settings = Settings(BOT_TOKEN="1:test", DATABASE_URL="unused")
    bot = AsyncMock()
    bot.send_message.return_value.message_id = 123
    container = AppContainer(settings, factory, bot, AsyncMock())
    monkeypatch.setattr(sync, "datetime", Mock(now=Mock(return_value=NOW)))
    monkeypatch.setattr(DeliveryService, "now", lambda self: NOW)
    monkeypatch.setattr(container.sync.source, "fetch_events", AsyncMock(return_value=[notice()]))
    async with factory.begin() as session:
        session.add(
            User(
                telegram_id=101,
                zone_subscriptions=[
                    UserZoneSubscription(display_name="Веденский район", normalized_name="district:веденский"),
                    UserZoneSubscription(display_name="Гудермесский район", normalized_name="district:гудермесский"),
                ],
            )
        )
    yield container
    if postgres:
        async with engine.begin() as conn:
            await conn.execute(DropSchema(schema, cascade=True))
    else:
        event.remove(Base, "load", restore_timezone)
    await engine.dispose()


async def deliver(app, events):
    app.sync.source.fetch_events.return_value = events
    result = await app.sync.sync()
    assert not result.error, result.error
    await app.delivery.recover()
    app.delivery.next_chat.clear()
    await app.delivery.drain()


async def journal(app):
    async with app.session_factory() as session:
        return list(await session.scalars(select(NotificationLog).order_by(NotificationLog.id)))


async def test_digest_restart_and_backfill(app):
    events = [notice(), notice(external_id=2, place="Гудермесский"), notice(14, 3)]
    app.sync.source.fetch_events.return_value = events
    await asyncio.gather(app.sync.sync(), app.sync.sync(origin="scheduled"))
    app.sync.source.fetch_events.assert_awaited_once()
    await asyncio.gather(app.delivery.drain(), app.delivery.drain())
    text = app.bot.send_message.await_args.args[1]
    assert text.count("09:00–16:00") == 1 and "14:00–16:00" in text
    assert "Веденский" in text and "Гудермесский" in text
    async with app.session_factory.begin() as session:
        user = await repo.get_user_by_telegram_id(session, 101)
        await repo.delete_user_zone_subscription(session, 101, 1)
        await session.flush()
        await repo.add_user_zone_subscription(
            session, user=user, display_name="Веденский район", normalized_name="district:веденский"
        )
        user.collect_until = NOW - timedelta(seconds=1)
    restarted = DeliveryService(app.settings, app.session_factory, app.bot)
    await restarted.recover()
    await restarted.drain()
    await deliver(app, [replace(e, external_id="new" + e.external_id) for e in events])
    app.bot.send_message.assert_awaited_once()
    eligible, sent = await journal(app)
    assert eligible.status == "eligible"
    assert sent.status == "sent" and len(sent.parts) == 3 and sent.telegram_message_id == 123


async def test_backfill_window_survives_restart_and_is_silent(app):
    await deliver(app, [notice(11)])
    async with app.session_factory.begin() as session:
        user = User(telegram_id=102)
        session.add(user)
        await session.flush()
        await repo.add_user_zone_subscription(
            session, user=user, display_name="Веденский район", normalized_name="district:веденский"
        )
        user.collect_until = NOW + timedelta(seconds=50)
    restarted = DeliveryService(app.settings, app.session_factory, app.bot)
    assert await restarted.drain() == 50
    restarted.now = lambda: NOW + timedelta(seconds=51)
    await restarted.drain()
    assert app.bot.send_message.await_count == 2
    assert app.bot.send_message.await_args.args[0] == 102
    assert app.bot.send_message.await_args.kwargs["disable_notification"]


@pytest.mark.parametrize("kind", ["unavailable", "cancelled"])
async def test_pause_then_admin_confirmation_and_return(app, kind):
    await deliver(app, [notice()])
    await deliver(app, [])
    await deliver(app, [notice()])
    await deliver(app, [])
    app.bot.send_message.assert_awaited_once()
    async with app.session_factory.begin() as session:
        [(identity, _, _, count)] = await review(session, app.delivery, "1", kind)
        assert count == 1
        proposal = dict(identity=identity, basis="официальная карточка", admin=7)
        assert await review(session, app.delivery, "1", kind, confirmation=proposal)
        assert not await review(session, app.delivery, "1", kind, confirmation=proposal)
    await deliver(app, [])
    assert app.bot.send_message.await_count == 2
    await deliver(app, [notice()])
    await deliver(app, [notice()])
    if kind == "unavailable":
        assert app.bot.send_message.await_count == 3
        assert "График подтверждён" in app.bot.send_message.await_args.args[1]
    else:
        assert app.bot.send_message.await_count == 2
        assert "отменило" in app.bot.send_message.await_args.args[1]


async def test_only_accepted_move_changes_baseline(app):
    await deliver(app, [notice()])
    app.sync.source.fetch_events.return_value = [notice(11, day=5)]
    await app.sync.sync()
    await deliver(app, [notice()])
    app.bot.send_message.assert_awaited_once()
    await deliver(app, [notice(11, day=5)])
    await deliver(app, [notice()])
    assert app.bot.send_message.await_count == 3
    assert "Было" in app.bot.send_message.await_args.args[1]
    assert "5 декабря" in app.bot.send_message.await_args.args[1]


@pytest.mark.parametrize("failure", [TimeoutError(), TelegramServerError(method=Mock(), message="502")])
async def test_ambiguous_result_is_never_replayed(app, failure):
    app.bot.send_message.side_effect = failure
    await deliver(app, [notice()])
    await deliver(app, [notice(), notice(external_id=2)])
    app.bot.send_message.assert_awaited_once()
    assert (await journal(app))[-1].status == "unknown"


@pytest.mark.parametrize("delay", [30, 31])
async def test_retry_after_rechecks_subscription_without_sleeping(app, delay):
    app.bot.send_message.side_effect = TelegramRetryAfter(method=Mock(), message="limit", retry_after=delay)
    await deliver(app, [notice()])
    row = (await journal(app))[-1]
    assert row.status == "retry" and row.retry_at == NOW + timedelta(seconds=delay)
    await deliver(app, [notice()])
    async with app.session_factory.begin() as session:
        await repo.delete_user_zone_subscription(session, 101, 1)
    app.delivery.now = lambda: NOW + timedelta(seconds=delay)
    await app.delivery.drain()
    app.bot.send_message.assert_awaited_once()


async def test_broadcast_forbidden_does_not_count_as_success_or_reactivate(app):
    async with app.session_factory() as session:
        broadcast = await repo.create_broadcast(session, 7, "Новости")
        await enqueue_broadcast(session, broadcast, NOW)
    app.bot.send_message.side_effect = TelegramForbiddenError(method=Mock(), message="blocked")
    await app.delivery.drain()
    async with app.session_factory.begin() as session:
        assert not await repo.user_history(session, 101)
        user = await repo.upsert_user(session, telegram_id=101, first_name=None, username=None)
        assert not user.is_active
    await deliver(app, [notice()])
    app.bot.send_message.assert_awaited_once()
    assert (await journal(app))[0].status == "forbidden"
    await app.delivery._finish_broadcasts()
    async with app.session_factory.begin() as session:
        profile = dict(telegram_id=101, first_name=None, username=None)
        stale = await repo.upsert_user(session, **profile, permission_at=NOW - timedelta(seconds=1))
        assert not stale.is_active
    async with app.session_factory.begin() as session:
        fresh = await repo.upsert_user(session, **profile, permission_at=NOW + timedelta(seconds=1))
        assert fresh.is_active


async def test_dry_run_counts_history_and_never_publishes_or_alerts(app):
    result = await app.sync.sync(dry_run=True)
    assert result.metrics["ready"] == result.metrics["recipients"] == 1
    assert not await journal(app)
    app.bot.send_message.assert_not_awaited()
    async with app.session_factory() as session:
        assert not await repo.latest_check_id(session)
    await deliver(app, [notice()])
    result = await app.sync.sync(dry_run=True)
    assert result.metrics["ready"] == 0 and result.metrics["skipped"] == {"already_sent": 1}


async def test_four_failed_polls_and_recovery_report_once_each(app):
    app.sync.source.fetch_events.side_effect = [ValueError("incomplete")] * 4 + [[notice()]]
    for _ in range(4):
        assert (await app.sync.sync()).error == "incomplete"
    assert (await app.sync.sync()).error is None
    assert [call.args[0] for call in app.log_hub.record_event.await_args_list] == ["ERROR", "INFO"]
    app.bot.send_message.assert_not_awaited()


def test_daily_poll_and_expiry_use_same_boundary_across_weekend():
    from app.services.schedule import fresh_snapshot, next_poll

    friday = NOW.replace(hour=19, minute=10)
    assert next_poll(friday, NOW.tzinfo) == friday.replace(minute=20)
    for offset in range(7):
        day = (NOW + timedelta(days=offset)).replace(hour=0)
        slots = []
        slot = next_poll(day, NOW.tzinfo)
        while slot.date() == day.date():
            slots.append(slot)
            slot = next_poll(slot, NOW.tzinfo)
        assert len(slots) == 96
        assert slots[0] == day.replace(hour=6) and slots[-1] == day.replace(hour=21, minute=50)
    check = SourceCheck(
        status="success",
        started_at=friday,
        checked_at=friday.replace(minute=20),
        map_snapshot={"scope": "all-territories"},
    )
    assert fresh_snapshot(check, friday.replace(minute=20)) is None


async def test_crash_after_claim_and_lost_commit_never_repeat(app):
    await app.sync.sync()
    request = await app.delivery._claim(1)
    assert request and (await journal(app))[-1].status == "sending"
    await deliver(app, [notice()])
    assert (await journal(app))[-1].status == "unknown"
    app.bot.send_message.assert_not_awaited()
    await deliver(app, [notice(11)])
    app.bot.send_message.assert_awaited_once()
    assert "Было" not in app.bot.send_message.await_args.args[1]


async def test_morning_requires_accepted_plan_and_four_hours(app):
    await deliver(app, [notice(), notice(11, 2)])
    async with app.session_factory.begin() as session:
        row = await session.scalar(select(NotificationLog).where(NotificationLog.status == "sent"))
        row.accepted_at = NOW - timedelta(hours=4)
    app.bot.send_message.side_effect = TelegramRetryAfter(method=Mock(), message="limit", retry_after=31)
    await deliver(app, [notice(), notice(11, 2)])
    assert "Напоминаем" in app.bot.send_message.await_args.args[1]
    async with app.session_factory.begin() as session:
        user = await repo.get_user_by_telegram_id(session, 101)
        user.reminders_enabled = False
    app.delivery.now = lambda: NOW + timedelta(seconds=32)
    await deliver(app, [notice(), notice(11, 2)])
    assert app.bot.send_message.await_count == 2


async def test_old_marks_suppress_initial_and_do_not_trigger_reminders(app):
    from app.db.models import Notification

    await app.sync.sync()
    async with app.session_factory.begin() as session:
        check = await repo.last_source_check(session)
        [(segment, data)] = check.map_snapshot["confirmed"].items()
        session.add(
            Notification(
                user_id=1,
                outage_segment_id=int(segment),
                segment_version=data["version"],
                notification_type="initial",
                sent_at=NOW - timedelta(days=1),
            )
        )
    await deliver(app, [notice()])
    await deliver(app, [notice(external_id=2)])
    app.bot.send_message.assert_not_awaited()
    await deliver(app, [notice(11, 2)])
    app.bot.send_message.assert_awaited_once()


async def test_two_nonempty_checks_trigger_one_review_and_no_automatic_cancellation(app, monkeypatch):
    remaining = notice(external_id=2, place="Шалинский")
    await deliver(app, [replace(notice(), url="https://chechenenergo.ru/event/1"), remaining])
    await deliver(app, [remaining])
    app.log_hub.record_event.assert_not_awaited()
    detail = AsyncMock(return_value="<p>Данные недоступны</p>")
    monkeypatch.setattr(sync, "fetch_detail_description", detail)
    for minutes in (10, 20):
        now = NOW + timedelta(minutes=minutes)
        sync.datetime.now.return_value = now
        app.delivery.now = Mock(return_value=now)
        await deliver(app, [remaining])
    detail.assert_awaited_once()
    app.log_hub.record_event.assert_awaited_once()
    app.bot.send_message.assert_awaited_once()


async def test_large_digest_only_marks_the_houses_actually_sent(app):
    houses = [str(n) for n in range(1000, 2100)]
    source = notice()
    segment = source.segments[0]
    locations = dict(segment.location_data, reasons={"district:веденский": "дома " + ", ".join(houses)})
    source = replace(source, segments=[replace(segment, location_data=locations)])
    await deliver(app, [source])
    first = app.bot.send_message.await_args.args[1]
    assert len(first) <= 4096 and houses[-1] not in first
    await deliver(app, [source])
    await deliver(app, [source])
    assert app.bot.send_message.await_count == 2
    second = app.bot.send_message.await_args.args[1]
    assert len(second) <= 4096 and "09:00–16:00" in second and "Веденский район" in second
    assert all((first + second).count(number) == 1 for number in houses if number != "2026")
