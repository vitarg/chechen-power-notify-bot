from datetime import date, time
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiohttp import ClientError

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
