import hmac
import json
import time
from datetime import date
from datetime import time as local_time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import pytest
from aiohttp.test_utils import TestClient, TestServer

from app.miniapp import web
from app.subscriptions.catalog import ZoneCatalog, ZoneCatalogEntry, ZonePublicationExample

TOKEN = "123456:test-token"
URL = "/miniapp/api/zones"
ENTRY = ZoneCatalogEntry(
    "Алхан-Чурт", "алхан-чурт", date(2026, 7, 29),
    ZonePublicationExample(date(2026, 7, 29), local_time(10), local_time(15, 30), "Часть г. Грозного: п.Алхан-Чурт"),
)


def headers(*, age=0, token=TOKEN):
    fields = {"auth_date": str(int(time.time()) - age), "user": json.dumps({"id": 123, "first_name": "Али"})}
    secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
    message = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    fields["hash"] = hmac.digest(secret, message.encode(), "sha256").hex()
    return {"Authorization": "tma " + urlencode(fields)}


@pytest.fixture
async def api(monkeypatch):
    session = AsyncMock()
    session.__aenter__.return_value = session
    container = Mock()
    container.session_factory.return_value = session
    container.settings.bot_token = TOKEN
    catalog = AsyncMock(return_value=ZoneCatalog([ENTRY]))
    monkeypatch.setattr(web.repo, "get_available_zone_catalog", catalog)
    monkeypatch.setattr(web.repo, "list_popular_zone_keys", AsyncMock(return_value=[]))
    async with TestClient(TestServer(web.create_app(container=container))) as client:
        yield client, session, catalog


@pytest.mark.parametrize("auth", [{}, {"token": "wrong"}, {"age": 86410}, {"age": -300}])
async def test_unsigned_or_invalid_launch_cannot_read_or_write(api, auth):
    client, _, catalog = api
    credentials = headers(**auth) if auth else {}
    for method in ("GET", "POST", "DELETE"):
        response = await client.request(method, URL, headers=credentials)
        assert response.status == 401
    catalog.assert_not_awaited()


async def test_catalog_and_saved_zones_are_scoped_to_signed_user(api, monkeypatch):
    client, session, _ = api
    saved = AsyncMock(return_value=[Mock(display_name="Алхан-Чурт", normalized_name="алхан-чурт")])
    monkeypatch.setattr(web.repo, "list_user_zone_subscriptions", saved)
    response = await client.get(URL + "?user_id=456", headers=headers())
    assert response.status == 200 and response.headers["Cache-Control"] == "no-store"
    body = await response.json()
    assert body["subscriptions"] == [{"name": ENTRY.display_name, "key": ENTRY.selection_key}]
    assert body["zones"] == [{
        "name": ENTRY.display_name, "key": ENTRY.selection_key, "kind": "zone", "lastMentionedOn": "2026-07-29",
        "example": {"date": "2026-07-29", "start": "10:00", "end": "15:30", "text": ENTRY.example.raw_zone},
    }]
    assert body["popular"] == []
    saved.assert_awaited_once_with(session, 123)


async def test_catalog_returns_only_valid_popular_zones(api, monkeypatch):
    client, _, _ = api
    monkeypatch.setattr(web.repo, "list_user_zone_subscriptions", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        web.repo,
        "list_popular_zone_keys",
        AsyncMock(
            return_value=[
                {"key": ENTRY.selection_key, "normalized_name": ENTRY.normalized_name, "subscribers": 6},
                {"key": "f" * 32, "normalized_name": "stale", "subscribers": 10},
            ]
        ),
    )
    response = await client.get(URL, headers=headers())
    assert response.status == 200
    assert (await response.json())["popular"] == [{"key": ENTRY.selection_key, "subscribers": 6}]


async def test_catalog_serializes_reference_entries_without_examples(api, monkeypatch):
    client, _, catalog = api
    district_entry = ZoneCatalogEntry(
        "Ахматовский район",
        "district:akhmatovsky",
        None,
        None,
        kind="district",
        subtitle="Грозный",
        map_id="akhmatovsky",
        group_id="грозный",
    )
    street_entry = ZoneCatalogEntry(
        "улица Попова · Ахматовский р-н",
        "street:akhmatovsky:street:попова",
        None,
        None,
        kind="street",
        subtitle="Грозный",
        aliases=("попова",),
        map_id="akhmatovsky",
        group_id="akhmatovsky",
    )
    catalog.return_value = ZoneCatalog([district_entry, street_entry])
    monkeypatch.setattr(web.repo, "list_user_zone_subscriptions", AsyncMock(return_value=[]))
    response = await client.get(URL, headers=headers())
    assert response.status == 200
    assert (await response.json())["zones"] == [
        {
            "name": "Ахматовский район",
            "key": district_entry.selection_key,
            "kind": "district",
            "subtitle": "Грозный",
            "mapId": "akhmatovsky",
            "groupId": "грозный",
        },
        {
            "name": "улица Попова · Ахматовский р-н",
            "key": street_entry.selection_key,
            "kind": "street",
            "subtitle": "Грозный",
            "aliases": ["попова"],
            "mapId": "akhmatovsky",
            "groupId": "akhmatovsky",
        },
    ]


async def test_catalog_preserves_approximate_duration_in_publication_example(api, monkeypatch):
    client, _, catalog = api
    entry = ZoneCatalogEntry(
        "Валерик", "валерик", date(2026, 12, 2),
        ZonePublicationExample(date(2026, 12, 2), local_time(15, 30), None, "с.Валерик", "1,5–2 часа"),
    )
    catalog.return_value = ZoneCatalog([entry])
    monkeypatch.setattr(web.repo, "list_user_zone_subscriptions", AsyncMock(return_value=[]))
    response = await client.get(URL, headers=headers())
    assert response.status == 200
    example = (await response.json())["zones"][0]["example"]
    assert (example["start"], example["end"], example["durationText"]) == ("15:30", None, "1,5–2 часа")


async def test_remove_uses_only_signed_users_saved_zones_and_is_idempotent(api, monkeypatch):
    client, session, catalog = api
    selected = Mock(normalized_name=ENTRY.normalized_name)
    other = Mock(normalized_name="другая зона")
    saved = AsyncMock(side_effect=[[other, selected], [other]])
    monkeypatch.setattr(web.repo, "list_user_zone_subscriptions", saved)
    assert (await client.delete(URL, headers=headers(), json={"key": "invalid"})).status == 400
    saved.assert_not_awaited()
    for _ in range(2):
        response = await client.delete(URL, headers=headers(), json={"key": ENTRY.selection_key, "user_id": 456})
        assert response.status == 200
        assert await response.json() == {"removedKey": ENTRY.selection_key}
    assert all(call.args == (session, 123) for call in saved.await_args_list)
    session.delete.assert_awaited_once_with(selected)
    session.commit.assert_awaited_once()
    catalog.assert_not_awaited()


async def test_create_subscription_validates_key_and_delivers_known_outages(api, monkeypatch):
    client, session, _ = api
    user = Mock()
    upsert = AsyncMock(return_value=user)
    add = AsyncMock(return_value=(Mock(display_name=ENTRY.display_name), True))
    deliver = AsyncMock()
    monkeypatch.setattr(web.repo, "upsert_user", upsert)
    monkeypatch.setattr(web.repo, "add_user_zone_subscription", add)
    monkeypatch.setattr(web.SyncService, "notify_known_segments_for_user", deliver)
    for key, status in [(None, 400), ("", 400), ("0" * 32, 409)]:
        assert (await client.post(URL, headers=headers(), json={"key": key})).status == status
    upsert.assert_not_awaited()
    response = await client.post(URL, headers=headers(), json={"key": ENTRY.selection_key, "user_id": 456})
    assert response.status == 200
    assert await response.json() == {"subscription": {"name": ENTRY.display_name, "key": ENTRY.selection_key}}
    upsert.assert_awaited_once_with(session, telegram_id=123, first_name="Али", username=None)
    add.assert_awaited_once_with(
        session,
        user=user,
        display_name=ENTRY.display_name,
        normalized_name=ENTRY.normalized_name,
    )
    session.commit.assert_awaited_once()
    deliver.assert_awaited_once_with(123)


async def test_backfill_keeps_successful_delivery_when_next_message_fails(monkeypatch):
    session = AsyncMock()
    session.__aenter__.return_value = session
    service = web.SyncService(settings=Mock(tz=ZoneInfo("Europe/Moscow")), session_factory=lambda: session, bot=Mock())
    user = Mock()
    monkeypatch.setattr(web.repo, "get_user_by_telegram_id", AsyncMock(return_value=user))
    now = web.datetime.now(web.MOSCOW)
    segments = [Mock(id=i, event_date=now.date() + web.timedelta(days=1), starts_at=local_time(9),
                     ends_at=local_time(12)) for i in [1, 2]]
    snapshot = {"scope": "all-territories", "from": str(now.date()), "through": str(segments[0].event_date),
                "confirmed": {"1": {"copies": []}, "2": {"copies": []}}}
    session.scalar.return_value = Mock(status="success", started_at=now, map_snapshot=snapshot)
    monkeypatch.setattr(web.repo, "confirmed_segments", AsyncMock(return_value=segments))
    monkeypatch.setattr(web.repo, "find_matching_zone_subscriptions", AsyncMock(return_value={user: [Mock()]}))
    monkeypatch.setattr(service, "_deliver_to_user", AsyncMock(side_effect=[1, OSError("Bot unavailable")]))
    with pytest.raises(OSError):
        await service.notify_known_segments_for_user(123)
    session.commit.assert_awaited_once()


async def test_patch_district_mode_and_delete_full_district_by_canonical_key(api, monkeypatch):
    client, session, _ = api
    district_entry = ZoneCatalogEntry(
        "Ахматовский район",
        "district:akhmatovsky",
        None,
        None,
        kind="district",
        subtitle="Грозный",
        map_id="akhmatovsky",
    )
    full_sub = Mock(display_name="Ахматовский район", normalized_name="district_full:akhmatovsky")
    all_sub = Mock(display_name="Ахматовский район", normalized_name="district:akhmatovsky")
    set_mode = AsyncMock(side_effect=[(full_sub, False), (all_sub, True), None])
    deliver = AsyncMock()
    monkeypatch.setattr(web.repo, "set_user_district_subscription_mode_by_key", set_mode)
    monkeypatch.setattr(web.SyncService, "notify_known_segments_for_user", deliver)

    bad = await client.patch(URL, headers=headers(), json={"key": district_entry.selection_key, "districtMode": "bad"})
    assert bad.status == 400

    # Narrowing all -> full does not trigger backfill
    resp_full = await client.patch(
        URL, headers=headers(), json={"key": district_entry.selection_key, "districtMode": "full"}
    )
    assert resp_full.status == 200
    assert await resp_full.json() == {
        "subscription": {"name": "Ахматовский район", "key": district_entry.selection_key, "districtMode": "full"}
    }
    deliver.assert_not_awaited()

    # Broadening full -> all triggers backfill
    resp_all = await client.patch(
        URL, headers=headers(), json={"key": district_entry.selection_key, "districtMode": "all"}
    )
    assert resp_all.status == 200
    assert await resp_all.json() == {
        "subscription": {"name": "Ахматовский район", "key": district_entry.selection_key, "districtMode": "all"}
    }
    deliver.assert_awaited_once_with(123)

    # Missing district subscription returns 404
    missing = await client.patch(
        URL, headers=headers(), json={"key": district_entry.selection_key, "districtMode": "full"}
    )
    assert missing.status == 404

    # Deleting a district_full subscription by canonical district key works
    monkeypatch.setattr(web.repo, "list_user_zone_subscriptions", AsyncMock(return_value=[full_sub]))
    deleted = await client.delete(URL, headers=headers(), json={"key": district_entry.selection_key})
    assert deleted.status == 200
    session.delete.assert_awaited_once_with(full_sub)


async def test_public_miniapp_stats_endpoint_validates_period_and_disables_caching(api, monkeypatch):
    client, _, _ = api
    fake_stats = AsyncMock(
        return_value={
            "period": "30d",
            "days": 30,
            "totalSegments": 3,
            "totalOutageDays": 2,
            "districts": [],
            "settlements": [],
            "streets": [],
        }
    )
    monkeypatch.setattr(web, "get_top_outage_places", fake_stats)

    bad = await client.get("/miniapp/api/stats?days=999")
    assert bad.status == 400

    # Public endpoint works without Telegram authorization header
    ok = await client.get("/miniapp/api/stats?days=30")
    assert ok.status == 200
    assert ok.headers["Cache-Control"] == "no-store"
    assert (await ok.json())["period"] == "30d"
    fake_stats.assert_awaited_once()


async def test_miniapp_settings_endpoint_reads_validates_and_updates(api, monkeypatch):
    client, _, _ = api
    stored = SimpleNamespace(reminders_enabled=True, quiet_hours_start=None, quiet_hours_end=None)
    monkeypatch.setattr(web.repo, "get_user_by_telegram_id", AsyncMock(return_value=stored))
    monkeypatch.setattr(web.repo, "upsert_user", AsyncMock(return_value=stored))

    async def fake_update(
        session,
        user,
        *,
        reminders_enabled=None,
        quiet_hours_start=None,
        quiet_hours_end=None,
        update_quiet_hours=False,
    ):
        del session
        if reminders_enabled is not None:
            user.reminders_enabled = reminders_enabled
        if update_quiet_hours:
            user.quiet_hours_start = quiet_hours_start
            user.quiet_hours_end = quiet_hours_end
        return user

    monkeypatch.setattr(web.repo, "update_user_notification_settings", fake_update)

    assert (await client.get("/miniapp/api/settings")).status == 401
    initial = await client.get("/miniapp/api/settings", headers=headers())
    assert initial.status == 200
    assert await initial.json() == {
        "settings": {"remindersEnabled": True, "quietHoursStart": None, "quietHoursEnd": None}
    }

    invalid = await client.patch(
        "/miniapp/api/settings",
        headers=headers(),
        json={"quietHoursStart": 22, "quietHoursEnd": 22},
    )
    assert invalid.status == 400

    updated = await client.patch(
        "/miniapp/api/settings",
        headers=headers(),
        json={"remindersEnabled": False, "quietHoursStart": 22, "quietHoursEnd": 8},
    )
    assert updated.status == 200
    assert await updated.json() == {
        "settings": {"remindersEnabled": False, "quietHoursStart": 22, "quietHoursEnd": 8}
    }

    cleared = await client.patch(
        "/miniapp/api/settings",
        headers=headers(),
        json={"quietHoursStart": None, "quietHoursEnd": None},
    )
    assert cleared.status == 200
    assert await cleared.json() == {
        "settings": {"remindersEnabled": False, "quietHoursStart": None, "quietHoursEnd": None}
    }
