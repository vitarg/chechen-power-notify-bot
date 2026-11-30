from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from aiohttp import web
from asyncpg import PostgresError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db import repositories as repo
from app.domain import SourceCheckStatus
from app.jobs.scheduler import source_sync_trigger

logger = logging.getLogger(__name__)
DIST = Path(__file__).resolve().parents[2] / "miniapp" / "dist"
MOSCOW = ZoneInfo("Europe/Moscow")
MAX_LOOKAHEAD = timedelta(days=30)


def create_app(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    *,
    dist: Path = DIST,
    source_timezone: str = "Europe/Moscow",
) -> web.Application:
    root = dist.resolve()
    schedule = source_sync_trigger(source_timezone)
    app = web.Application()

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

        if session_factory is None:
            return _json({"error": "source_unavailable"}, status=503)
        try:
            async with asyncio.timeout(5), session_factory() as session:
                check = await repo.last_source_check(session, source="chechenenergo")
        except (OSError, PostgresError, SQLAlchemyError):
            logger.warning("Cannot read mini app schedule", exc_info=True)
            return _json({"error": "source_unavailable"}, status=503)
        if check is None or check.status != SourceCheckStatus.SUCCESS or not check.map_snapshot:
            return _json({"error": "source_unavailable"}, status=503)
        next_sync = schedule.get_next_fire_time(None, check.checked_at + timedelta(seconds=1))
        snapshot = check.map_snapshot
        selected = day.isoformat()
        rows = snapshot["days"].get(selected, [])
        complete = rows is not None and selected not in snapshot.get("incompleteDays", [])
        if (
            now >= next_sync + timedelta(hours=1)
            or not snapshot["from"] <= selected <= snapshot["through"]
            or (not rows and not complete)
        ):
            return _json({"error": "source_unavailable"}, status=503)
        return _json(
            {
                "date": selected,
                "outages": rows,
                "complete": complete,
                "updatedAt": check.checked_at.isoformat(),
                "availableThrough": min(snapshot["through"], upper_bound.isoformat()),
            }
        )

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

    app.router.add_get("/miniapp/api/outages", outages)
    app.router.add_get("/miniapp", index_redirect)
    app.router.add_get("/miniapp/{path:.*}", static)
    return app


def _json(data: dict, *, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})
