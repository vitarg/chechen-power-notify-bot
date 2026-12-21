from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from aiogram.utils.web_app import safe_parse_webapp_init_data
from aiohttp import web
from asyncpg import PostgresError
from sqlalchemy.exc import SQLAlchemyError

from app.admin import service as admin_service
from app.services.container import AppContainer
from app.services.sync import SyncService
from app.subscriptions.outage_stats import get_top_outage_places, parse_stats_period

logger = logging.getLogger(__name__)
ADMIN_STATIC = Path(__file__).resolve().parent / "static"
MOSCOW = ZoneInfo("Europe/Moscow")


@dataclass(frozen=True)
class AdminIdentity:
    auth_mode: str  # "tma" | "token"
    telegram_id: int
    display_name: str


def _json(data: Any, *, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


def authenticate_admin(
    request: web.Request,
    container: AppContainer | None,
) -> tuple[AdminIdentity | None, web.Response | None]:
    if container is None:
        return None, _json({"error": "service_unavailable"}, status=503)

    auth_header = request.headers.get("Authorization", "").strip()
    scheme, _, raw = auth_header.partition(" ")
    scheme_lower = scheme.lower()
    settings = container.settings

    if scheme_lower == "tma" and raw:
        try:
            launch = safe_parse_webapp_init_data(settings.bot_token, raw)
        except (TypeError, ValueError):
            return None, _json({"error": "unauthorized"}, status=401)
        age = datetime.now(MOSCOW).timestamp() - launch.auth_date.timestamp()
        if launch.user is None or not -60 <= age <= timedelta(days=1).total_seconds():
            return None, _json({"error": "unauthorized"}, status=401)
        if launch.user.id not in settings.admin_ids:
            return None, _json({"error": "forbidden"}, status=403)
        name = launch.user.first_name or launch.user.username or str(launch.user.id)
        return AdminIdentity(auth_mode="tma", telegram_id=launch.user.id, display_name=name), None

    if scheme_lower == "bearer" and raw:
        expected = settings.admin_token
        if not expected:
            return None, _json({"error": "token_auth_disabled"}, status=403)
        if not hmac.compare_digest(raw, expected):
            return None, _json({"error": "unauthorized"}, status=401)
        primary_admin = settings.admin_ids[0] if settings.admin_ids else 0
        return AdminIdentity(auth_mode="token", telegram_id=primary_admin, display_name="Admin"), None

    return None, _json({"error": "unauthorized"}, status=401)


def register_admin_routes(app: web.Application, container: AppContainer | None) -> None:
    root = ADMIN_STATIC.resolve()

    async def admin_redirect(request: web.Request) -> web.Response:
        raise web.HTTPPermanentRedirect(location=request.rel_url.with_path("/admin/").with_query(request.query))

    async def admin_static(request: web.Request) -> web.FileResponse:
        relative = request.match_info.get("path") or "index.html"
        parts = Path(relative).parts
        if not parts or parts[0] == "api" or any(part.startswith(".") for part in parts):
            raise web.HTTPNotFound()
        try:
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise web.HTTPNotFound()
        except (ValueError, OSError, RuntimeError) as exc:
            raise web.HTTPNotFound() from exc
        return web.FileResponse(path, headers={"Cache-Control": "no-cache"})

    async def me(request: web.Request) -> web.Response:
        identity, error = authenticate_admin(request, container)
        if error:
            return error
        assert identity is not None and container is not None
        launch = urlsplit(container.settings.miniapp_url or "")
        # The local server serves the Mini App under /miniapp/ without Caddy.
        use_root = launch.netloc == request.host and launch.path == "/"
        return _json(
            {
                "authMode": identity.auth_mode,
                "miniappPath": "/" if use_root else "/miniapp/",
                "telegramId": identity.telegram_id,
                "displayName": identity.display_name,
                "channelConfigured": bool(container.settings.channel_id),
                "notifyEvents": container.settings.admin_notify_events,
            }
        )

    async def overview(request: web.Request) -> web.Response:
        identity, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        if request.query.get("refresh") == "1":
            admin_service.clear_channel_cache()
        try:
            async with container.session_factory() as session:
                data = await admin_service.get_overview_stats(
                    session,
                    bot=container.bot,
                    settings=container.settings,
                )
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to build admin overview", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(data)

    async def timeseries(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        try:
            days = int(request.query.get("days", "30"))
        except ValueError:
            days = 30
        try:
            async with container.session_factory() as session:
                data = await admin_service.get_timeseries(session, settings=container.settings, days=days)
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to load admin timeseries", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(data)

    async def users(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        query = request.query.get("q")
        filter_mode = request.query.get("filter", "all")
        try:
            limit = int(request.query.get("limit", "50"))
            offset = int(request.query.get("offset", "0"))
        except ValueError:
            return _json({"error": "invalid_pagination"}, status=400)
        try:
            async with container.session_factory() as session:
                data = await admin_service.list_users(
                    session,
                    query=query,
                    filter_mode=filter_mode,
                    limit=limit,
                    offset=offset,
                )
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to list users for admin", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(data)

    async def logs(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        level = request.query.get("level")
        category = request.query.get("category")
        query = request.query.get("q")
        source = request.query.get("source", "all")
        try:
            limit = int(request.query.get("limit", "100"))
        except ValueError:
            limit = 100
        try:
            async with container.session_factory() as session:
                data = await admin_service.list_logs(
                    session,
                    container.log_hub,
                    level=level,
                    category=category,
                    query=query,
                    source=source,
                    limit=limit,
                )
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to read admin logs from DB, falling back to memory", exc_info=True)
            items = container.log_hub.recent_memory_logs(level=level, category=category, query=query, limit=limit)
            data = {"items": items, "total": len(items)}
        return _json(data)

    async def test_alert(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        sent = await container.log_hub.send_test_alert()
        return _json({"sent": sent})

    async def sync_status(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        try:
            async with container.session_factory() as session:
                checks = await admin_service.list_source_checks(session, limit=15)
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to fetch source checks", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json({"checks": checks})

    async def trigger_sync(request: web.Request) -> web.Response:
        identity, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None and identity is not None
        dry_run = False
        if request.can_read_body:
            try:
                body = await request.json()
                if not isinstance(body, dict) or type(body.get("dry_run")) is not bool:
                    return _json({"error": "invalid_sync_mode"}, status=400)
                dry_run = body["dry_run"]
            except ValueError:
                return _json({"error": "invalid_sync_mode"}, status=400)
        sync_service = SyncService(
            settings=container.settings,
            session_factory=container.session_factory,
            bot=container.bot,
            log_hub=container.log_hub,
        )
        result = await sync_service.sync(dry_run=dry_run)
        return _json(
            {
                "dryRun": result.dry_run,
                "eventsFound": result.events_found,
                "segmentsFound": result.segments_found,
                "notificationsSent": result.notifications_sent,
                "metrics": result.metrics,
                "error": result.error,
            }
        )

    async def broadcasts_list(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        try:
            async with container.session_factory() as session:
                items = await admin_service.list_broadcasts(session, limit=25)
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to list broadcasts", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json({"items": items})

    async def broadcasts_send(request: web.Request) -> web.Response:
        identity, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None and identity is not None
        try:
            body = await request.json()
        except ValueError:
            return _json({"error": "invalid_json"}, status=400)
        text = body.get("text") if isinstance(body, dict) else None
        if not isinstance(text, str) or not text.strip():
            return _json({"error": "empty_text"}, status=400)
        try:
            async with container.session_factory() as session:
                result = await admin_service.execute_broadcast(
                    session,
                    bot=container.bot,
                    admin_telegram_id=identity.telegram_id,
                    text=text,
                    settings=container.settings,
                    log_hub=container.log_hub,
                )
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to send broadcast", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(result)

    async def snapshot_now(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        try:
            async with container.session_factory() as session:
                snap = await admin_service.record_metrics_snapshot(
                    session,
                    bot=container.bot,
                    settings=container.settings,
                )
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to record metrics snapshot", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(
            {
                "id": snap.id,
                "recordedAt": snap.recorded_at.isoformat(),
                "totalUsers": snap.total_users,
                "channelSubscribers": snap.channel_subscribers,
            }
        )

    async def outage_stats(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        try:
            days = parse_stats_period(request.query.get("days"))
        except ValueError:
            return _json({"error": "invalid_period"}, status=400)
        today = datetime.now(container.settings.tz).date()
        try:
            async with container.session_factory() as session:
                data = await get_top_outage_places(session, today=today, days=days, limit=15)
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to build admin outage stats", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(data)

    async def unmatched_segments(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        try:
            limit = int(request.query.get("limit", "30"))
        except ValueError:
            limit = 30
        try:
            async with container.session_factory() as session:
                data = await admin_service.list_unmatched_segments(session, limit=limit)
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to list unmatched segments", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(data)

    async def unmatched_streets(request: web.Request) -> web.Response:
        _, error = authenticate_admin(request, container)
        if error:
            return error
        assert container is not None
        period = request.query.get("days", "90")
        if period not in {"30", "90"}:
            return _json({"error": "invalid_period"}, status=400)
        today = datetime.now(container.settings.tz).date()
        try:
            async with container.session_factory() as session:
                data = await admin_service.list_unmatched_streets(session, today=today, days=int(period))
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Failed to list unmatched streets", exc_info=True)
            return _json({"error": "db_error"}, status=503)
        return _json(data)

    app.router.add_get("/admin/api/me", me)
    app.router.add_get("/admin/api/overview", overview)
    app.router.add_get("/admin/api/outage-stats", outage_stats)
    app.router.add_get("/admin/api/unmatched-segments", unmatched_segments)
    app.router.add_get("/admin/api/unmatched-streets", unmatched_streets)
    app.router.add_get("/admin/api/timeseries", timeseries)
    app.router.add_get("/admin/api/users", users)
    app.router.add_get("/admin/api/logs", logs)
    app.router.add_post("/admin/api/logs/test-alert", test_alert)
    app.router.add_get("/admin/api/sync/status", sync_status)
    app.router.add_post("/admin/api/sync", trigger_sync)
    app.router.add_get("/admin/api/broadcasts", broadcasts_list)
    app.router.add_post("/admin/api/broadcasts", broadcasts_send)
    app.router.add_post("/admin/api/snapshot", snapshot_now)
    app.router.add_get("/admin", admin_redirect)
    app.router.add_get("/admin/{path:.*}", admin_static)
