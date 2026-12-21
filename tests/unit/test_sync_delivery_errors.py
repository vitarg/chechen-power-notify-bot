import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiohttp import ClientError
from sqlalchemy import create_engine

from app.db.models import Outage, OutageSegment, SourceCheck, User, UserZoneSubscription
from app.domain import NotificationType
from app.services import sync
from app.sources.chechenenergo import parse_event_payload

NOW = datetime(2026, 12, 4, 8, tzinfo=ZoneInfo("Europe/Moscow"))
EVENT = parse_event_payload({"id": 1, "start_date": "2026-12-04",
                             "description": "с 09:00 до 16:00 Весь Веденский район"})


@pytest.fixture
def delivery(monkeypatch):
    session = AsyncMock()
    session.__aenter__.return_value = session
    settings = Mock(tz=ZoneInfo("Europe/Moscow"), lookahead_days=7, legacy_address_matching_enabled=False)
    service = sync.SyncService(settings=settings, session_factory=lambda: session, bot=AsyncMock(), log_hub=AsyncMock())
    monkeypatch.setattr(sync, "datetime", Mock(now=Mock(return_value=NOW)))
    segment = OutageSegment(id=10, version=1, **vars(EVENT.segments[0]), status="active", created_at=NOW)
    outage = Outage(external_id="1", segments=[segment], event_date=NOW.date())
    check = SourceCheck(id=1, started_at=NOW, checked_at=NOW, status="success", consecutive_errors=0,
                        map_snapshot={"scope": "all-territories", "from": "2026-12-03", "through": "2026-12-11",
                                      "confirmed": {"10": {"version": 1, "initial": True, "copies": [[10, 1]]}}})

    async def publish(session, **kwargs):
        check.map_snapshot = kwargs["map_snapshot"]
        return check

    monkeypatch.setattr(service.source, "fetch_events", AsyncMock(return_value=[EVENT]))
    monkeypatch.setattr(sync.repo, "last_source_check", AsyncMock(return_value=check))
    monkeypatch.setattr(sync.repo, "latest_check_id", AsyncMock(return_value=1))
    monkeypatch.setattr(sync.repo, "schedule_outages", AsyncMock(return_value=[outage]))
    monkeypatch.setattr(sync.repo, "upsert_outage_event", AsyncMock(return_value=(outage, [], False)))
    monkeypatch.setattr(sync.repo, "record_source_success", AsyncMock(side_effect=publish))
    session.scalars.return_value = [segment]
    session.execute.return_value = Mock()
    session.execute.return_value.all.return_value = []
    settings.error_alert_threshold = 3
    users = [User(id=i, telegram_id=100 + i, is_active=True, reminders_enabled=True) for i in range(1, 4)]
    monkeypatch.setattr(sync.repo, "create_notification", AsyncMock(return_value=Mock()))
    return service, session, segment, users


async def test_sync_commits_other_deliveries_after_bad_request(delivery, monkeypatch, caplog):
    service, session, segment, users = delivery
    zone = UserZoneSubscription(display_name="Веденский район", normalized_name="district:веденский", created_at=NOW)
    targets = {user: [zone] for user in users}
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
    assert session.commit.await_count == 3  # Source, then both successful deliveries.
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

    check = sync.repo.last_source_check.return_value
    assert await service._deliver_to_user(
        session, users[0], segment, [], [], NotificationType.INITIAL, check=check
    ) == sent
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
    monkeypatch.setattr(sync.repo, "find_matching_zone_subscriptions", AsyncMock(return_value={user: [zone]}))
    service.bot.send_message.side_effect = TelegramForbiddenError(method=Mock(), message="blocked")

    assert await service.notify_known_segments_for_user(user.telegram_id) == 0
    assert user.is_active is False
    session.delete.assert_not_awaited()
    session.commit.assert_awaited_once()


async def test_reminders_continue_after_network_errors(delivery, monkeypatch):
    service, session, segment, users = delivery
    zone = UserZoneSubscription(display_name="Веденский район", normalized_name="district:веденский", created_at=NOW)
    targets = {user: [zone] for user in users}
    monkeypatch.setattr(sync.repo, "find_matching_zone_subscriptions", AsyncMock(return_value=targets))
    service.bot.send_message.side_effect = [TimeoutError(), ClientError(), None]

    assert await service.send_today_reminders() == 1
    assert session.delete.await_count == 2
    session.commit.assert_awaited_once()
    assert service.log_hub.record_event.await_args.kwargs["details"] == {"failed": 2}


@pytest.fixture
def current_event(delivery, monkeypatch):
    service, session, segment, users = delivery
    now = NOW
    event = EVENT
    outage = segment.outage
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

    await asyncio.gather(service.sync(), manual.sync())

    assert fetches == [set()]
    assert committed == {user.id for user in users}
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
    session.execute.return_value.all.return_value = [(users[0].id, NOW)]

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
            "CREATE TABLE notifications (user_id, outage_segment_id, segment_version, notification_type, sent_at)"
        )
        connection.exec_driver_sql(
            "INSERT INTO notifications VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
            [(1, 10, 1, kind.value), (2, 10, 0, kind.value), (2, 11, 1, kind.value)],
        )
        session.execute.side_effect = connection.execute
        assert (await service.sync()).notifications_sent == 1
    service.bot.send_message.assert_awaited_once()
    assert service.bot.send_message.await_args.args[0] == 102


@pytest.mark.parametrize("excluded", ["past", "superseded", "missing", "dry_run"])
async def test_sync_skips_ineligible_retries(delivery, current_event, excluded):
    service, session, segment, _ = delivery
    if excluded == "past":
        segment.event_date -= timedelta(days=1)
    elif excluded == "superseded":
        segment.status = "superseded"
    elif excluded == "missing":
        service.source.fetch_events.return_value = []

    await service.sync(dry_run=excluded == "dry_run")

    sync.repo.create_notification.assert_not_awaited()
    service.bot.send_message.assert_not_awaited()


async def test_empty_calendar_pauses_all_paths_and_return_respects_history(delivery, current_event, monkeypatch):
    service, session, segment, users = delivery
    service.source.fetch_events.return_value = []
    monkeypatch.setattr(sync.repo, "get_user_by_telegram_id", AsyncMock(return_value=users[0]))
    assert (await service.sync()).error is None
    snapshot = sync.repo.last_source_check.return_value.map_snapshot
    assert snapshot["incompleteDays"] == ["2026-12-04"] and snapshot["confirmed"] == {}
    assert await service.notify_known_segments_for_user(101) == 0
    assert await service.send_today_reminders() == 0
    assert segment.status == "active"
    service.source.fetch_events.return_value = [EVENT]
    session.execute.return_value.all.return_value = [(u.id, NOW) for u in users]
    assert (await service.sync()).error is None
    assert sync.repo.last_source_check.return_value.map_snapshot["incompleteDays"] == []
    service.bot.send_message.assert_not_awaited()


async def test_dry_run_counts_history_and_never_publishes_or_alerts(delivery, current_event):
    service, session, _, _ = delivery
    session.execute.return_value.all.return_value = [(1, NOW)]
    result = await service.sync(dry_run=True)
    assert result.metrics["ready"] == result.metrics["recipients"] == 2
    assert result.metrics["skipped"] == {"already_sent": 1}
    service.source.fetch_events.side_effect = ValueError("broken page")
    assert (await service.sync(dry_run=True)).error == "broken page"
    sync.repo.upsert_outage_event.assert_not_awaited()
    sync.repo.record_source_success.assert_not_awaited()
    session.commit.assert_not_awaited()
    service.log_hub.record_event.assert_not_awaited()
    service.bot.send_message.assert_not_awaited()


async def test_end_and_reminder_cutoffs(delivery, current_event):
    service, session, segment, users = delivery
    session.execute.return_value.all.return_value = [(1, NOW - timedelta(hours=4)), (2, NOW - timedelta(minutes=239))]
    users[2].reminders_enabled = False
    assert await service.send_today_reminders() == 1
    assert service.bot.send_message.await_args.args[0] == 101
    segment.starts_at = NOW.time()
    assert await service.send_today_reminders() == 0
    segment.starts_at = NOW.replace(hour=6, minute=30).time()
    segment.ends_at = None
    segment.duration_text = "1,5–2 часа"
    assert (await service.sync()).notifications_sent == 0
    service.bot.send_message.assert_awaited_once()


async def test_new_check_during_telegram_wait_blocks_retry(delivery, current_event, monkeypatch):
    service, _, _, _ = delivery
    monkeypatch.setattr(sync.asyncio, "sleep", AsyncMock())
    service.bot.send_message.side_effect = TelegramRetryAfter(method=Mock(), message="slow", retry_after=1)
    sync.repo.latest_check_id.side_effect = [1, 2, 2, 2]
    assert (await service.sync()).notifications_sent == 0
    service.bot.send_message.assert_awaited_once()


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
    check = SourceCheck(status="success", started_at=friday, checked_at=friday.replace(minute=20),
                        map_snapshot={"scope": "all-territories"})
    assert fresh_snapshot(check, friday.replace(minute=20)) is None


async def test_replacement_id_keeps_delivery_history_without_a_phantom_missing_card(delivery, current_event):
    from dataclasses import replace

    service, session, first, users = delivery
    replacement = replace(EVENT, external_id="2")
    second = OutageSegment(id=11, version=1, **vars(EVENT.segments[0]), status="active")
    outage = Outage(external_id="2", segments=[second], event_date=NOW.date())
    service.source.fetch_events.return_value = [replacement]
    sync.repo.upsert_outage_event.return_value = outage, [second], True
    session.scalars.return_value = [second]
    session.execute.return_value.all.return_value = [(user.id, NOW) for user in users]
    assert (await service.sync()).notifications_sent == 0
    snapshot = sync.repo.last_source_check.return_value.map_snapshot
    assert snapshot["incompleteDays"] == []
    assert snapshot["confirmed"]["11"]["copies"] == [[10, 1], [11, 1]]

    sync.repo.schedule_outages.return_value = [first.outage, outage]
    revised = parse_event_payload({"id": 2, "start_date": "2026-12-04",
                                   "description": "с 12:00 до 15:00 Весь Веденский район"})
    service.source.fetch_events.return_value = [revised]
    second.status = "superseded"
    current = OutageSegment(id=12, version=2, **vars(revised.segments[0]), status="active")
    sync.repo.upsert_outage_event.return_value = outage, [current], False
    session.scalars.return_value = [current]
    assert (await service.sync()).error is None
    assert sync.repo.last_source_check.return_value.map_snapshot["incompleteDays"] == []


async def test_four_failed_polls_and_recovery_report_once_each(delivery, monkeypatch):
    service, _, _, _ = delivery
    check = sync.repo.last_source_check.return_value

    async def record_error(*args, **kwargs):
        check.status = "error"
        check.consecutive_errors += 1
        return check

    monkeypatch.setattr(sync.repo, "record_source_error", record_error)
    service.source.fetch_events.side_effect = [ValueError("incomplete")] * 4 + [[EVENT]]
    for _ in range(4):
        assert (await service.sync()).error == "incomplete"
    assert (await service.sync()).error is None
    assert [call.args[0] for call in service.log_hub.record_event.await_args_list] == ["ERROR", "INFO"]
    service.bot.send_message.assert_not_awaited()
