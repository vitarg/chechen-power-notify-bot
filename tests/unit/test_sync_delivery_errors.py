import asyncio
from datetime import date, datetime, time, timedelta
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiohttp import ClientError
from sqlalchemy import create_engine

from app.db.models import OutageSegment, User, UserZoneSubscription
from app.domain import NotificationType
from app.services import sync


@pytest.fixture
def delivery(monkeypatch):
    session = AsyncMock()
    session.__aenter__.return_value = session
    settings = Mock(tz=ZoneInfo("Europe/Moscow"), lookahead_days=7, legacy_address_matching_enabled=False)
    service = sync.SyncService(settings=settings, session_factory=lambda: session, bot=AsyncMock(), log_hub=AsyncMock())
    segment = OutageSegment(
        id=10, version=1, event_date=date(2026, 12, 4), starts_at=time(9), ends_at=time(16),
        raw_zone="Весь Веденский район", normalized_zone="весь веденский район", district="веденский",
        streets=[], landmarks=[], segment_hash="h",
    )
    users = [User(id=i, telegram_id=100 + i, is_active=True, reminders_enabled=True) for i in range(1, 4)]
    monkeypatch.setattr(sync.repo, "create_notification", AsyncMock(return_value=Mock()))
    return service, session, segment, users


async def test_sync_commits_other_deliveries_after_bad_request(delivery, monkeypatch, caplog):
    service, session, segment, users = delivery
    event = Mock(external_id="1", segments=[segment])
    monkeypatch.setattr(service.source, "fetch_events", AsyncMock(return_value=[event]))
    monkeypatch.setattr(sync, "build_map_snapshot", Mock())
    monkeypatch.setattr(sync.repo, "upsert_outage_event", AsyncMock(return_value=(Mock(), [segment], True)))
    monkeypatch.setattr(sync.repo, "record_source_success", AsyncMock())
    targets = {user: [] for user in users}
    monkeypatch.setattr(sync.repo, "find_matching_zone_subscriptions", AsyncMock(return_value=targets))
    rows = [Mock() for _ in users]
    sync.repo.create_notification.side_effect = rows
    service.bot.send_message.side_effect = [None, TelegramBadRequest(method=Mock(), message="secret"), None]

    result = await service.sync()

    assert result == sync.SyncResult(1, 1, 2)
    assert [call.args[0] for call in service.bot.send_message.await_args_list] == [101, 102, 103]
    session.delete.assert_awaited_once_with(rows[1])
    session.flush.assert_awaited_once()
    sync.repo.record_source_success.assert_awaited_once()
    session.commit.assert_awaited_once()
    assert "telegram_id=102" in caplog.text
    assert "secret" not in caplog.text
    warning = service.log_hub.record_event.await_args
    assert warning.args[:2] == ("WARNING", "sync")
    assert warning.kwargs == {"details": {"failed": 1}, "notify_telegram": False}


@pytest.mark.parametrize(("delay", "sent"), [(30, 1), (31, 0), (2, 0)])
async def test_retry_after_is_bounded(delivery, monkeypatch, delay, sent):
    service, session, segment, users = delivery
    sleep = AsyncMock()
    monkeypatch.setattr(sync.asyncio, "sleep", sleep)
    limit = TelegramRetryAfter(method=Mock(), message="slow down", retry_after=delay)
    service.bot.send_message.side_effect = [limit, None if sent else limit]

    assert await service._deliver_to_user(session, users[0], segment, [], [], NotificationType.INITIAL) == sent
    if delay <= 30:
        sleep.assert_awaited_once_with(delay)
        first, retry = service.bot.send_message.await_args_list
        assert first == retry
    else:
        sleep.assert_not_awaited()
        service.bot.send_message.assert_awaited_once()
    assert session.delete.await_count == 1 - sent


async def test_forbidden_persists_inactive_user_on_backfill(delivery, monkeypatch):
    service, session, segment, users = delivery
    user = users[0]
    zone = UserZoneSubscription(display_name="Веденский район", normalized_name="district:веденский")
    monkeypatch.setattr(sync.repo, "get_user_by_telegram_id", AsyncMock(return_value=user))
    monkeypatch.setattr(sync.repo, "future_segments", AsyncMock(return_value=[segment]))
    monkeypatch.setattr(sync.repo, "find_matching_zone_subscriptions", AsyncMock(return_value={user: [zone]}))
    service.bot.send_message.side_effect = TelegramForbiddenError(method=Mock(), message="blocked")

    assert await service.notify_known_segments_for_user(user.telegram_id) == 0
    assert user.is_active is False
    session.delete.assert_not_awaited()
    session.commit.assert_awaited_once()


async def test_reminders_continue_after_network_errors(delivery, monkeypatch):
    service, session, segment, users = delivery
    monkeypatch.setattr(sync.repo, "active_segments_for_date", AsyncMock(return_value=[segment]))
    targets = {user: [] for user in users}
    monkeypatch.setattr(sync.repo, "find_matching_zone_subscriptions", AsyncMock(return_value=targets))
    service.bot.send_message.side_effect = [TimeoutError(), ClientError(), None]

    assert await service.send_today_reminders() == 1
    assert session.delete.await_count == 2
    session.commit.assert_awaited_once()
    assert service.log_hub.record_event.await_args.kwargs["details"] == {"failed": 2}


@pytest.fixture
def current_event(delivery, monkeypatch):
    service, session, segment, users = delivery
    now = datetime.now(service.settings.tz)
    segment.event_date = now.date()
    segment.status = "active"
    segment.created_at = segment.updated_at = now
    event = Mock(external_id="1", segments=[segment])
    outage = Mock(segments=[segment])
    monkeypatch.setattr(service.source, "fetch_events", AsyncMock(return_value=[event]))
    monkeypatch.setattr(sync, "build_map_snapshot", Mock())
    monkeypatch.setattr(sync.repo, "upsert_outage_event", AsyncMock(return_value=(outage, [], False)))
    monkeypatch.setattr(sync.repo, "record_source_success", AsyncMock())
    zone = UserZoneSubscription(display_name="Веденский район", normalized_name="district:веденский", created_at=now)
    targets = {user: [zone] for user in users}
    monkeypatch.setattr(sync.repo, "find_matching_zone_subscriptions", AsyncMock(return_value=targets))
    return event, outage, targets


async def test_parallel_syncs_wait_for_commit_and_notify_each_user_once(delivery, current_event, monkeypatch):
    service, session, _, users = delivery
    event, _, _ = current_event
    manual = sync.SyncService(settings=service.settings, session_factory=service.session_factory, bot=service.bot)
    committed = set()
    fetches = []

    async def fetch_events(start, end):
        fetches.append(committed.copy())
        return [event]

    async def commit():
        await asyncio.sleep(0)  # Дать второму запуску стартовать до завершения коммита.
        committed.update(call.kwargs["user_id"] for call in sync.repo.create_notification.await_args_list)

    for source in (service.source, manual.source):
        monkeypatch.setattr(source, "fetch_events", fetch_events)
    session.commit.side_effect = commit
    session.scalars.side_effect = lambda query: committed.copy()

    await asyncio.gather(service.sync(), manual.sync())

    assert fetches == [set(), {user.id for user in users}]
    assert sorted(call.args[0] for call in service.bot.send_message.await_args_list) == [101, 102, 103]


@pytest.mark.parametrize(("version", "kind"), [(1, NotificationType.INITIAL), (2, NotificationType.UPDATE)])
async def test_next_sync_retries_only_failed_active_recipient(delivery, current_event, version, kind):
    service, session, segment, users = delivery
    _, outage, _ = current_event
    segment.version = version
    if version > 1:
        segment.created_at -= timedelta(days=1)
    sync.repo.upsert_outage_event.side_effect = [(outage, [segment], version == 1), (outage, [], False)]
    forbidden = TelegramForbiddenError(method=Mock(), message="blocked")
    service.bot.send_message.side_effect = [None, TimeoutError(), forbidden, None]

    assert (await service.sync()).notifications_sent == 1
    assert service.bot.send_message.await_count == 3
    assert not users[2].is_active
    session.delete.assert_awaited_once()
    session.scalars.return_value = [users[0].id]

    assert (await service.sync()).notifications_sent == 1
    assert [call.args[0] for call in service.bot.send_message.await_args_list] == [101, 102, 103, 102]
    assert sync.repo.create_notification.await_args.kwargs["notification_type"] == kind
    assert service.bot.send_message.await_args.args[1].startswith(sync.NOTIFICATION_LABELS[kind])


@pytest.mark.parametrize("kind", list(NotificationType))
async def test_any_delivery_for_current_version_blocks_retry(delivery, current_event, kind):
    service, session, segment, users = delivery
    _, _, targets = current_event
    targets[users[2]] = [UserZoneSubscription(created_at=segment.created_at + timedelta(seconds=1))]
    with create_engine("sqlite://").connect() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE notifications (user_id, outage_segment_id, segment_version, notification_type)"
        )
        connection.exec_driver_sql(
            "INSERT INTO notifications VALUES (?, ?, ?, ?)",
            [(1, 10, 1, kind.value), (2, 10, 0, kind.value), (2, 11, 1, kind.value)],
        )
        session.scalars.side_effect = connection.scalars
        assert (await service.sync()).notifications_sent == 1
    service.bot.send_message.assert_awaited_once()
    assert service.bot.send_message.await_args.args[0] == 102


@pytest.mark.parametrize("excluded", ["past", "superseded", "missing", "dry_run"])
async def test_sync_skips_ineligible_retries(delivery, current_event, excluded):
    service, session, segment, _ = delivery
    event, _, _ = current_event
    if excluded == "past":
        segment.event_date -= timedelta(days=1)
    elif excluded == "superseded":
        segment.status = "superseded"
    elif excluded == "missing":
        event.segments = []

    await service.sync(dry_run=excluded == "dry_run")

    session.scalars.assert_not_awaited()
    service.bot.send_message.assert_not_awaited()
