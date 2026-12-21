"""One process, one sender. Only the journal survives a restart."""

import asyncio
import logging
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from time import monotonic

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiohttp import ClientConnectorError
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.bot.keyboards import share_keyboard
from app.db import repositories as repo
from app.db.models import Broadcast, Notification, NotificationLog, OutageSegment, SourceCheck, User
from app.services.digests import Source, action_key, decide, project, share_url
from app.services.schedule import fresh_snapshot, unavailable

logger = logging.getLogger(__name__)


async def load_sources(session, snapshot):
    versions = snapshot["confirmed"]
    sources = []
    for segment in await repo.confirmed_segments(session, versions):
        info = versions[str(segment.id)]
        outage = segment.outage
        for external_id, revision, url in info.get(
            "sources", [(outage.external_id, outage.current_version, outage.source_url)]
        ):
            sources.append(Source(segment, external_id, revision, url, info["copies"]))
    paused = await session.scalars(
        select(OutageSegment)
        .where(
            OutageSegment.status == "active",
            OutageSegment.decision.is_not(None),
            OutageSegment.event_date.between(
                date.fromisoformat(snapshot["from"]), date.fromisoformat(snapshot["through"])
            ),
        )
        .options(selectinload(OutageSegment.outage))
    )
    for s in paused:
        outage = s.outage
        if (
            s.decision
            and s.decision["version"] == s.version
            and (outage.pause_reason in ("missing", "cancellation") or s.decision["kind"] == "cancelled")
            and not any([s.id, s.version] in entry["copies"] for entry in versions.values())
        ):
            sources.append(Source(s, outage.external_id, outage.current_version, "", [[s.id, s.version]], s.decision))
    return sources


async def recipients(session, user_id=None):
    query = (
        select(User)
        .where(User.is_active.is_(True))
        .options(selectinload(User.zone_subscriptions), selectinload(User.addresses))
        .order_by(User.id)
    )
    if user_id is not None:
        query = query.where(User.id == user_id).with_for_update()
    cursor = 0
    while users := list(await session.scalars(query.where(User.id > cursor).limit(500))):
        cursor = users[-1].id
        ids = [u.id for u in users]
        history = defaultdict(list)
        for row in await session.scalars(
            select(NotificationLog).where(NotificationLog.user_id.in_(ids)).order_by(NotificationLog.id)
        ):
            history[row.user_id].append(row)
        archive = defaultdict(list)
        for row in await session.execute(
            select(
                Notification.user_id,
                Notification.outage_segment_id,
                Notification.segment_version,
                Notification.notification_type,
                OutageSegment.event_date,
            )
            .join(OutageSegment)
            .where(Notification.user_id.in_(ids))
        ):
            archive[row.user_id].append(row)
        checks = {s.known_check_id for u in users for s in u.zone_subscriptions if s.known_check_id}
        known = {}
        if checks:
            for check_id, versions in await session.execute(
                select(SourceCheck.id, SourceCheck.map_snapshot["confirmed"]).where(SourceCheck.id.in_(checks))
            ):
                known[check_id] = {tuple(pair) for info in (versions or {}).values() for pair in info["copies"]}
        for user in users:
            yield user, history[user.id], archive[user.id], known


async def record_coverage(session, snapshot, now, legacy):
    sources = await load_sources(session, snapshot)
    if not sources:
        return
    async for user, history, _, known in recipients(session):
        seen = {(p["start"], p["end"]) for r in history if r.status == "eligible" for p in r.parts}
        plans = project(user, sources, now, known, legacy)
        new = []
        for p in plans.values():
            interval = (p["start"], p["end"])
            if (
                not p["decision"]
                and not p["backfill"]
                and datetime.fromisoformat(p["start"]) > now
                and interval not in seen
            ):
                new.append(p)
                seen.add(interval)
        if new:
            session.add(
                NotificationLog(
                    user_id=user.id,
                    status="eligible",
                    notification_type="coverage",
                    text="",
                    parts=new,
                    silent=True,
                    due_at=now,
                )
            )


async def preview(session, events, now, end, legacy):
    existing = await repo.schedule_outages(session, now.date() - timedelta(days=1), end)
    by_id = {o.external_id: o for o in existing}
    sources = []
    skipped = Counter()
    for event in events:
        if not event.schedule_complete or not now.date() - timedelta(days=1) <= event.event_date <= end:
            skipped[event.problem or "incomplete"] += 1
            continue
        outage = by_id.get(event.external_id)
        revision = outage.current_version + int(outage.content_hash != event.content_hash) if outage else 1
        for segment in event.segments:
            matches = [
                s
                for o in existing
                for s in o.segments
                if s.status == "active"
                and s.segment_hash == segment.segment_hash
                and s.location_data == segment.location_data
            ]
            if any(s.decision and s.decision["kind"] == "cancelled" for s in matches):
                skipped["cancelled"] += 1
                continue
            sources.append(
                Source(segment, event.external_id, revision, event.url, [[s.id, s.version] for s in matches])
            )
    published = {e.external_id for e in events if e.schedule_complete}
    for outage in existing:
        if outage.external_id in published:
            continue
        for segment in outage.segments:
            if segment.status == "active" and segment.decision and segment.version == segment.decision["version"]:
                sources.append(
                    Source(
                        segment,
                        outage.external_id,
                        outage.current_version,
                        "",
                        [[segment.id, segment.version]],
                        segment.decision,
                    )
                )
    ready = deferred = people = 0
    async for user, history, archive, known in recipients(session):
        result = decide(user, sources, history, archive, known, now, legacy)
        ready += len(result.messages)
        deferred += bool(result.deadlines)
        people += bool(result.messages or result.deadlines)
        skipped.update(result.skipped)
    return dict(ready=ready, deferred=deferred, recipients=people, skipped=dict(skipped))


async def enqueue_broadcast(session, broadcast, now):
    users = await repo.get_all_active_users(session)
    broadcast.status = "pending" if users else "sent"
    if not users:
        broadcast.sent_at = now
    for user in users:
        session.add(
            NotificationLog(
                user_id=user.id,
                status="pending",
                notification_type="broadcast",
                parts=[{"broadcast": broadcast.id}],
                text=broadcast.text,
                silent=False,
                due_at=now,
            )
        )
    await session.commit()


class DeliveryService:
    def __init__(self, settings, session_factory, bot):
        self.settings = settings
        self.factory = session_factory
        self.bot = bot
        self.event = asyncio.Event()
        self.lock = asyncio.Lock()
        self.next_chat = {}
        self.next_request = 0.0

    def wake(self):
        self.event.set()

    def now(self):
        return datetime.now(self.settings.tz)

    async def recover(self):
        async with self.factory.begin() as session:
            await session.execute(
                update(NotificationLog)
                .where(NotificationLog.status == "sending")
                .values(status="unknown", error="interrupted")
            )

    async def _finish_broadcasts(self):
        async with self.factory.begin() as session:
            pending = (
                select(NotificationLog.id)
                .where(
                    NotificationLog.status.in_(("pending", "retry", "sending")),
                    NotificationLog.notification_type == "broadcast",
                    NotificationLog.parts[0]["broadcast"].as_integer() == Broadcast.id,
                )
                .exists()
            )
            await session.execute(
                update(Broadcast)
                .where(Broadcast.status == "pending", ~pending)
                .values(status="sent", sent_at=self.now())
            )

    async def run(self):
        while True:
            self.event.clear()
            delay = 60
            try:
                await self.recover()
                if self.settings.delivery_enabled:
                    delay = await self.drain()
                    await self._finish_broadcasts()
            except Exception:
                logger.warning("Delivery pass interrupted", exc_info=True)
            try:
                await asyncio.wait_for(self.event.wait(), delay)
            except TimeoutError:
                pass

    async def _candidates(self, session, user_id=None):
        now = self.now()
        check = await repo.last_source_check(session, source="chechenenergo")
        snapshot = fresh_snapshot(check, now) if self.factory not in unavailable else None
        sources = await load_sources(session, snapshot) if snapshot and "confirmed" in snapshot else []
        async for user, history, archive, known in recipients(session, user_id):
            result = decide(
                user, sources, history, archive, known, self.now(), self.settings.legacy_address_matching_enabled
            )
            queued = []
            for row in history:
                if row.status == "retry" and row.error == "TelegramRetryAfter" and row.retry_at > now:
                    result.deadlines.append(row.retry_at)
                    result.messages.clear()
                    queued.clear()
                    break
                if row.notification_type == "broadcast" and row.status in ("pending", "retry"):
                    if row.retry_at and row.retry_at > now:
                        result.deadlines.append(row.retry_at)
                    else:
                        queued.append(row)
            yield user, result, queued, history, check, sources

    async def drain(self):
        async with self.lock:
            due = []
            deadlines = []
            async with self.factory() as session:
                async for user, result, queued, _, _, _ in self._candidates(session):
                    deadlines.extend(result.deadlines)
                    if result.messages or queued:
                        priority = 2
                        if result.messages:
                            priority = int(
                                all(
                                    p["kind"] in ("initial", "backfill", "reminder")
                                    for m in result.messages
                                    for p in m.parts
                                )
                            )
                        due.append((priority, user.id, user.telegram_id))
            for priority, uid, chat in sorted(due):
                if priority == 2 and self.event.is_set():
                    # New schedule work can interrupt a long broadcast.
                    break
                wait = self.next_chat.get(chat, 0) - monotonic()
                if wait > 0:
                    deadlines.append(self.now() + timedelta(seconds=wait))
                    continue
                await asyncio.sleep(max(0, self.next_request - monotonic()))
                # Re-read after the limiter. No database transaction spans Telegram I/O.
                request = await self._claim(uid)
                if request:
                    self.next_request = monotonic() + 0.05
                    self.next_chat[chat] = monotonic() + 1
                    await self._send(*request)
                    deadlines.append(self.now() + timedelta(seconds=1))
            self.next_chat = {k: v for k, v in self.next_chat.items() if v > monotonic()}
            return max(0, min([60, *((d - self.now()).total_seconds() for d in deadlines)]))

    async def _claim(self, uid):
        async with self.factory.begin() as session:
            async for user, result, queued, history, check, sources in self._candidates(session, uid):
                now = self.now()
                markup = None
                if result.messages:
                    if (
                        not fresh_snapshot(check, now)
                        or await repo.latest_check_id(session) != check.id
                        or self.factory in unavailable
                    ):
                        return None
                    message = result.messages[0]
                    if url := share_url(message.parts, sources):
                        markup = share_keyboard(url)
                    keys = {action_key(p) for p in message.parts}
                    attempts = 0
                    due = min((datetime.fromisoformat(p["due"]) for p in message.parts if "due" in p), default=now)
                    for old in history:
                        if old.status != "retry" or old.notification_type == "broadcast":
                            continue
                        if any(action_key(p) in keys for p in old.parts):
                            attempts = max(attempts, old.attempts)
                            due = min(due, old.due_at)
                            old.status = "superseded"
                    row = NotificationLog(
                        user_id=uid,
                        notification_type=message.parts[0]["kind"],
                        parts=message.parts,
                        text=message.text,
                        silent=message.silent,
                        attempts=attempts,
                        due_at=due,
                    )
                    session.add(row)
                elif queued:
                    row = queued[0]
                else:
                    return None
                row.status = "sending"
                row.attempts += 1
                row.retry_at = None
                await session.flush()
                return row.id, user.telegram_id, row.text, row.silent, row.attempts, markup

    async def _send(self, row_id, chat, text, silent, attempts, markup):
        retry = error = message_id = None
        try:
            response = await self.bot.send_message(chat, text, disable_notification=silent, reply_markup=markup)
            message_id = response.message_id
            status = "sent"
        except Exception as exc:
            error = type(exc).__name__
            if isinstance(exc, TelegramForbiddenError):
                status = "forbidden"
            elif isinstance(exc, TelegramRetryAfter):
                status, retry = "retry", exc.retry_after
            elif isinstance(exc, (TelegramBadRequest, ValueError)):
                status = "failed"
            elif isinstance(exc, (ClientConnectorError, ConnectionRefusedError)) or isinstance(
                exc.__cause__ or exc.__context__, ClientConnectorError
            ):
                status = "failed"
                if attempts <= 3:
                    status, retry = "retry", (30, 120, 600)[attempts - 1]
            else:
                status = "unknown"
        now = self.now()
        async with self.factory.begin() as session:
            row = await session.get(NotificationLog, row_id)
            if not row:
                return
            row.status, row.error = status, error
            if status == "retry":
                row.retry_at = now + timedelta(seconds=retry)
            if status == "sent":
                row.accepted_at, row.telegram_message_id = now, message_id
            if status == "forbidden":
                await session.execute(
                    update(User).where(User.id == row.user_id).values(is_active=False, forbidden_at=now)
                )
                await session.execute(
                    update(NotificationLog)
                    .where(NotificationLog.user_id == row.user_id, NotificationLog.status.in_(("pending", "retry")))
                    .values(status="superseded")
                )
            if row.notification_type == "broadcast" and status == "sent":
                await session.execute(
                    update(Broadcast)
                    .where(Broadcast.id == row.parts[0]["broadcast"])
                    .values(sent_count=Broadcast.sent_count + 1)
                )
