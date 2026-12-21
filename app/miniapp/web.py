from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram.utils.web_app import safe_parse_webapp_init_data
from aiohttp import web
from asyncpg import PostgresError
from sqlalchemy import or_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.admin.routes import register_admin_routes
from app.db import repositories as repo
from app.db.models import SourceCheck, User
from app.miniapp import seo
from app.miniapp.snapshot import snapshot_day
from app.services.container import AppContainer
from app.services.notification_prefs import serialize_notification_settings, validate_quiet_hours
from app.services.schedule import fresh_snapshot, next_poll, unavailable
from app.subscriptions.catalog import ZoneCatalogEntry, zone_selection_key
from app.subscriptions.outage_stats import get_top_outage_places, parse_stats_period
from app.subscriptions.reference import (
    canonical_subscription_term,
    district_subscription_mode,
    district_term_for_mode,
    parse_district_term,
)

logger = logging.getLogger(__name__)
DIST = Path(__file__).resolve().parents[2] / "miniapp" / "dist"
MOSCOW = ZoneInfo("Europe/Moscow")
MAX_LOOKAHEAD = timedelta(days=30)


def create_app(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    *,
    dist: Path = DIST,
    source_timezone: str = "Europe/Moscow",
    container: AppContainer | None = None,
) -> web.Application:
    root = dist.resolve()
    app = web.Application()

    async def latest_check() -> SourceCheck | None:
        if session_factory is None or session_factory in unavailable:
            return None
        try:
            async with asyncio.timeout(5), session_factory() as session:
                return await repo.last_source_check(session, source="chechenenergo")
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Cannot read mini app schedule", exc_info=True)
            return None

    async def outages(request: web.Request) -> web.Response:
        now = datetime.now(MOSCOW)
        today = now.date()
        upper_bound = today + MAX_LOOKAHEAD
        dates = request.query.getall("date", [])
        try:
            day = date.fromisoformat(dates[0]) if len(dates) == 1 else None
        except ValueError:
            day = None
        if day is None or day.isoformat() != dates[0] or not today <= day <= upper_bound:
            return _json({"error": "invalid_date"}, status=400)

        check = await latest_check()
        now = datetime.now(MOSCOW)
        snapshot = fresh_snapshot(check, now)
        failure_body = {"error": "source_unavailable"}
        if check and check.last_success_at:
            failure_body["updatedAt"] = check.last_success_at.isoformat()
        selected = day.isoformat()
        if not snapshot:
            return _json(failure_body, status=503)
        rows, complete = snapshot_day(snapshot, day, now)
        if not rows and not complete:
            return _json(failure_body, status=503)
        if any("subscriptionZones" not in row for row in rows):
            try:
                async with asyncio.timeout(5), session_factory() as session:
                    saved_zones = await repo.saved_card_zones(session, day)
            except (OSError, PostgresError, SQLAlchemyError):
                logger.warning("Cannot recover subscription zones for older schedule", exc_info=True)
                saved_zones = {}
            rows = [
                row if "subscriptionZones" in row else {**row, "subscriptionZones": saved_zones.get(row["id"], [])}
                for row in rows
            ]
        return _json(
            {
                "date": selected,
                "outages": rows,
                "complete": complete,
                "updatedAt": check.checked_at.isoformat(),
                "nextCheckAt": next_poll(check.started_at or check.checked_at, source_timezone).isoformat(),
                "availableThrough": min(snapshot["through"], upper_bound.isoformat()),
            }
        )

    def _auth_tma(request: web.Request):
        scheme, _, raw = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "tma" or not raw:
            return None, _json({"error": "unauthorized"}, status=401)
        if container is None:
            return None, _json({"error": "source_unavailable"}, status=503)
        try:
            launch = safe_parse_webapp_init_data(container.settings.bot_token, raw)
        except (TypeError, ValueError):
            return None, _json({"error": "unauthorized"}, status=401)
        age = datetime.now(MOSCOW).timestamp() - launch.auth_date.timestamp()
        if launch.user is None or not -60 <= age <= timedelta(days=1).total_seconds():
            return None, _json({"error": "unauthorized"}, status=401)
        request["permission_at"] = launch.auth_date if launch.user.allows_write_to_pm else None
        return launch.user, None

    async def _restore_permission(session, request, telegram_id):
        granted = request["permission_at"]
        if not granted:
            return
        restored = await session.execute(
            update(User)
            .where(
                User.telegram_id == telegram_id,
                User.is_active.is_(False),
                or_(User.forbidden_at.is_(None), User.forbidden_at < granted),
            )
            .values(is_active=True)
        )
        if restored.rowcount:
            await session.commit()
            container.delivery.wake()

    async def zones(request: web.Request) -> web.Response:
        telegram_user, auth_error = _auth_tma(request)
        if auth_error is not None:
            return auth_error
        assert container is not None and telegram_user is not None
        key = None
        requested_mode = None
        if request.method in {"POST", "DELETE", "PATCH"}:
            try:
                payload = await request.json()
            except ValueError:
                return _json({"error": "invalid_zone"}, status=400)
            key = payload.get("key") if isinstance(payload, dict) else None
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
                return _json({"error": "invalid_zone"}, status=400)
            if request.method == "PATCH":
                requested_mode = payload.get("districtMode") if isinstance(payload, dict) else None
                if requested_mode not in ("all", "full"):
                    return _json({"error": "invalid_mode"}, status=400)
            elif request.method == "POST" and isinstance(payload, dict) and "districtMode" in payload:
                requested_mode = payload.get("districtMode")
                if requested_mode not in ("all", "full"):
                    return _json({"error": "invalid_mode"}, status=400)
        try:
            async with container.session_factory() as session:
                if request.method != "POST":
                    await _restore_permission(session, request, telegram_user.id)
                if request.method == "DELETE":
                    saved = await repo.list_user_zone_subscriptions(session, telegram_user.id)
                    for subscription in saved:
                        canonical = canonical_subscription_term(subscription.normalized_name)
                        if zone_selection_key(canonical) == key:
                            await session.delete(subscription)
                            await session.commit()
                            container.delivery.wake()
                            break
                    return _json({"removedKey": key})
                if request.method == "PATCH":
                    updated = await repo.set_district_mode(
                        session, telegram_user.id, key, requested_mode, payload.get("version")
                    )
                    if updated is None:
                        return _json({"error": "zone_unavailable"}, status=404)
                    saved_zone, valid = updated
                    if not valid:
                        return _json({"error": "stale_version"}, status=409)
                    subscription = _serialize_subscription(saved_zone)
                    await session.commit()
                    container.delivery.wake()
                    return _json({"subscription": subscription})
                catalog = await repo.get_available_zone_catalog(session)
                if key is None:
                    saved = await repo.list_user_zone_subscriptions(session, telegram_user.id)
                    popular_raw = await repo.list_popular_zone_keys(session)
                    popular = [
                        {"key": item["key"], "subscribers": item["subscribers"]}
                        for item in popular_raw
                        if catalog.get_by_selection_key(str(item["key"])) is not None
                    ]
                    return _json({
                        "subscriptions": [_serialize_subscription(item) for item in saved],
                        "zones": [_serialize_zone_entry(entry) for entry in catalog.entries],
                        "popular": popular,
                    })
                entry = catalog.get_by_selection_key(key)
                if entry is None:
                    return _json({"error": "zone_unavailable"}, status=409)
                user = await repo.upsert_user(
                    session, telegram_id=telegram_user.id, first_name=telegram_user.first_name,
                    username=telegram_user.username,
                    permission_at=request["permission_at"], allow_new=bool(request["permission_at"]),
                )
                target_norm = entry.normalized_name
                if requested_mode and (district_id := parse_district_term(entry.normalized_name)):
                    target_norm = district_term_for_mode(district_id, requested_mode)
                saved_zone, _ = await repo.add_user_zone_subscription(
                    session,
                    user=user,
                    display_name=entry.display_name,
                    normalized_name=target_norm,
                )
                subscription = _serialize_subscription(saved_zone, fallback_normalized_name=target_norm)
                await session.commit()
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Cannot complete mini app subscription request", exc_info=True)
            return _json({"error": "source_unavailable"}, status=503)
        container.delivery.wake()
        return _json({"subscription": subscription})

    async def user_settings(request: web.Request) -> web.Response:
        telegram_user, auth_error = _auth_tma(request)
        if auth_error is not None:
            return auth_error
        assert container is not None and telegram_user is not None
        if request.method == "GET":
            try:
                async with container.session_factory() as session:
                    await _restore_permission(session, request, telegram_user.id)
                    user = await repo.get_user_by_telegram_id(session, telegram_user.id)
            except (OSError, PostgresError, SQLAlchemyError):
                logger.warning("Cannot load mini app user settings", exc_info=True)
                return _json({"error": "source_unavailable"}, status=503)
            return _json({"settings": serialize_notification_settings(user)})

        try:
            payload = await request.json()
        except ValueError:
            return _json({"error": "invalid_settings"}, status=400)
        if not isinstance(payload, dict):
            return _json({"error": "invalid_settings"}, status=400)

        reminders_enabled = None
        if "remindersEnabled" in payload:
            if not isinstance(payload["remindersEnabled"], bool):
                return _json({"error": "invalid_settings"}, status=400)
            reminders_enabled = payload["remindersEnabled"]

        update_quiet = "quietHoursStart" in payload or "quietHoursEnd" in payload
        quiet_start = None
        quiet_end = None
        if ("quietHoursStart" in payload) != ("quietHoursEnd" in payload):
            return _json({"error": "invalid_quiet_hours"}, status=400)
        if update_quiet:
            try:
                quiet_start, quiet_end = validate_quiet_hours(
                    payload.get("quietHoursStart"),
                    payload.get("quietHoursEnd"),
                )
            except ValueError:
                return _json({"error": "invalid_quiet_hours"}, status=400)

        try:
            async with container.session_factory() as session:
                user = await repo.upsert_user(
                    session,
                    telegram_id=telegram_user.id,
                    first_name=telegram_user.first_name,
                    username=telegram_user.username,
                    permission_at=request["permission_at"], allow_new=bool(request["permission_at"]),
                )
                version = payload.get("version")
                if type(version) is not int or version != user.settings_version:
                    return _json({"error": "stale_version"}, status=409)
                await repo.update_user_notification_settings(
                    session,
                    user,
                    reminders_enabled=reminders_enabled,
                    quiet_hours_start=quiet_start,
                    quiet_hours_end=quiet_end,
                    update_quiet_hours=update_quiet,
                )
                result = serialize_notification_settings(user)
                await session.commit()
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Cannot update mini app user settings", exc_info=True)
            return _json({"error": "source_unavailable"}, status=503)
        container.delivery.wake()
        return _json({"settings": result})

    async def stats(request: web.Request) -> web.Response:
        try:
            days = parse_stats_period(request.query.get("days"))
        except ValueError:
            return _json({"error": "invalid_period"}, status=400)
        factory = session_factory or (container.session_factory if container is not None else None)
        if factory is None:
            return _json({"error": "source_unavailable"}, status=503)
        today = datetime.now(MOSCOW).date()
        try:
            async with asyncio.timeout(5), factory() as session:
                payload = await get_top_outage_places(session, today=today, days=days, limit=10)
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Cannot read mini app outage stats", exc_info=True)
            return _json({"error": "source_unavailable"}, status=503)
        return _json(payload)

    async def index_redirect(request: web.Request) -> web.Response:
        raise web.HTTPPermanentRedirect(location=request.rel_url.with_path("/miniapp/").with_query(request.query))

    async def static(request: web.Request) -> web.FileResponse:
        relative = request.match_info["path"] or "index.html"
        parts = Path(relative).parts
        if not parts or parts[0] == "api" or any(part.startswith(".") for part in parts):
            raise web.HTTPNotFound()
        try:
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise web.HTTPNotFound()
        except (ValueError, OSError, RuntimeError) as exc:
            raise web.HTTPNotFound() from exc
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"} if relative == "index.html" else {})

    # The standalone preview serves the map and its assets without Caddy.
    assets = seo.page_assets(root, "/miniapp/" if container is None else "/")

    async def schedule_page(request: web.Request) -> web.Response:
        place = seo.PLACES.get(request.match_info.get("slug", ""))
        if place is None:
            raise web.HTTPNotFound()
        if not request.path.endswith("/"):
            raise web.HTTPPermanentRedirect(location=request.rel_url.with_path(place.path).with_query(request.query))
        check = await latest_check()
        now = datetime.now(MOSCOW)
        return seo.schedule_page(place, request.query.get("street", ""), check, now, assets)

    # Caddy rewrites public paths to /miniapp internally. Keep public links prefix-free.
    for prefix in ("", "/miniapp"):
        app.router.add_get(prefix + "/robots.txt", seo.robots)
        app.router.add_get(prefix + "/sitemap.xml", seo.sitemap)
        app.router.add_get(prefix + seo.BASE.rstrip("/"), schedule_page)
        app.router.add_get(prefix + seo.BASE, schedule_page)
        app.router.add_get(prefix + seo.BASE + "{slug}", schedule_page)
        app.router.add_get(prefix + seo.BASE + "{slug}/", schedule_page)

    app.router.add_get("/miniapp/api/outages", outages)
    app.router.add_get("/miniapp/api/stats", stats)
    app.router.add_get("/miniapp/api/settings", user_settings, allow_head=False)
    app.router.add_patch("/miniapp/api/settings", user_settings)
    app.router.add_get("/miniapp/api/zones", zones, allow_head=False)
    app.router.add_post("/miniapp/api/zones", zones)
    app.router.add_patch("/miniapp/api/zones", zones)
    app.router.add_delete("/miniapp/api/zones", zones)
    app.router.add_get("/miniapp", index_redirect)
    app.router.add_get("/miniapp/{path:.*}", static)
    register_admin_routes(app, container)
    return app


def _serialize_subscription(item, *, fallback_normalized_name: str | None = None) -> dict:
    raw_norm = (
        item.normalized_name
        if isinstance(getattr(item, "normalized_name", None), str)
        else fallback_normalized_name
    )
    canonical = canonical_subscription_term(raw_norm or "")
    payload = {"name": item.display_name, "key": zone_selection_key(canonical)}
    if raw_norm and (mode := district_subscription_mode(raw_norm)):
        payload["districtMode"] = mode
        payload["version"] = f"{item.id}.{item.mode_version}"
    return payload


def _serialize_zone_entry(entry: ZoneCatalogEntry) -> dict:
    payload: dict = {
        "name": entry.display_name,
        "key": entry.selection_key,
        "kind": entry.kind,
    }
    if entry.subtitle:
        payload["subtitle"] = entry.subtitle
    if entry.aliases:
        payload["aliases"] = list(entry.aliases)
    if entry.map_id:
        payload["mapId"] = entry.map_id
    if entry.group_id:
        payload["groupId"] = entry.group_id
    if entry.last_mentioned_on is not None:
        payload["lastMentionedOn"] = entry.last_mentioned_on.isoformat()
    if entry.example is not None:
        payload["example"] = {
            "date": entry.example.event_date.isoformat(),
            "start": entry.example.starts_at.strftime("%H:%M"),
            "end": entry.example.ends_at.strftime("%H:%M") if entry.example.ends_at else None,
            **({"durationText": duration} if (duration := entry.example.duration_text) else {}),
            "text": entry.example.raw_zone,
        }
    return payload


def _json(data: dict, *, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})
