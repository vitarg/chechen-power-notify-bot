from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from random import uniform
from time import monotonic

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.admin.logging_hub import AdminLogHub
from app.config import Settings
from app.db import repositories as repo
from app.miniapp.snapshot import build_map_snapshot
from app.services.delivery import DeliveryService, preview, record_coverage
from app.services.publication import publish_schedule
from app.services.schedule import next_poll, unavailable
from app.sources.chechenenergo import ChechenenergoClient, fetch_detail_description, html_to_text

logger = logging.getLogger(__name__)


@dataclass
class _PollSignals:
    failed: bool = False
    recovered: bool = False
    alerts: list[str] = field(default_factory=list)
    recheck: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class SyncResult:
    events_found: int
    segments_found: int
    dry_run: bool = False
    error: str | None = None
    metrics: dict = field(default_factory=dict, compare=False)


class SyncService:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        delivery: DeliveryService,
        log_hub: AdminLogHub | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.delivery = delivery
        self._running = None
        self._next_attempt = 0
        self._sync_lock = asyncio.Lock()
        self.log_hub = log_hub
        self.source = ChechenenergoClient(settings.source_api_url)

    async def sync(self, *, dry_run: bool = False, origin: str = "manual") -> SyncResult:
        if dry_run:
            async with self._sync_lock:
                return await self._poll(True, origin, _PollSignals())

        requested = datetime.now(self.settings.tz)
        while self._running and not self._running.done():
            started, result = await asyncio.shield(self._running)
            if requested < next_poll(started, self.settings.tz):
                return result
        if origin == "scheduled" and monotonic() < self._next_attempt:
            return SyncResult(0, 0, error="Опрос отложен после ошибки источника")
        signals = _PollSignals()
        self._running = asyncio.create_task(self._working_poll(origin, signals))
        _, result = await asyncio.shield(self._running)
        self.delivery.wake()
        await self._report_poll(signals, result)
        return result

    async def _working_poll(self, origin, signals):
        async with self._sync_lock:
            started = datetime.now(self.settings.tz)
            return started, await self._poll(False, origin, signals)

    async def _report_poll(self, signals: _PollSignals, result: SyncResult):
        if not self.log_hub:
            return
        if signals.failed and result.error:
            await self.log_hub.record_event("ERROR", "sync", f"Сбой опроса Чеченэнерго: {result.error[:300]}")
        if signals.recovered:
            await self.log_hub.record_event("INFO", "sync", "Опрос Чеченэнерго восстановлен.", notify_telegram=True)
        for external_id, url in signals.recheck:
            # Diagnostic only. The detail page cannot reinstate a missing calendar entry.
            try:
                async with asyncio.timeout(15), httpx.AsyncClient() as client:
                    text = html_to_text(await fetch_detail_description(client, url))
                status = "доступна" if text else "пустая"
            except (TimeoutError, httpx.HTTPError, ValueError, KeyError):
                status = "недоступна"
            signals.alerts.append(f"Страница №{external_id} {status}")
        if signals.alerts:
            await self.log_hub.record_event(
                "WARNING",
                "sync",
                "Рассылка приостановлена. "
                + ", ".join(signals.alerts)
                + "\nПроверить и уточнить: /clarify ID unavailable или /clarify ID cancelled и основание",
                notify_telegram=True,
            )

    async def _poll(self, dry_run: bool, origin: str, signals: _PollSignals) -> SyncResult:
        started = datetime.now(self.settings.tz)
        start = started.date() - timedelta(days=1)
        end = started.date() + timedelta(days=self.settings.lookahead_days)
        metrics = {"origin": origin, "from": str(start), "through": str(end)}
        before = monotonic()
        check_id = None
        try:
            events = await self.source.fetch_events(start, end)
            checked = datetime.now(self.settings.tz)
            metrics.update(self.source.metrics, response_at=checked.isoformat())
            snapshot = build_map_snapshot(events, start, end)
            count = sum(len(event.segments) for event in events)
            async with self.session_factory() as session:
                if dry_run:
                    metrics["snapshot_bytes"] = len(json.dumps(snapshot, ensure_ascii=False).encode())
                    metrics["elapsed_ms"] = round((monotonic() - before) * 1000)
                    metrics.update(
                        await preview(session, events, started, end, self.settings.legacy_address_matching_enabled)
                    )
                    return SyncResult(len(events), count, dry_run=True, metrics=metrics)
                previous = await repo.last_source_check(session, source="chechenenergo")
                signals.alerts, signals.recheck = await publish_schedule(session, events, snapshot, started, previous)
                metrics["snapshot_bytes"] = len(json.dumps(snapshot, ensure_ascii=False).encode())
                metrics["elapsed_ms"] = round((monotonic() - before) * 1000)
                check = await repo.record_source_success(
                    session, started_at=started, checked_at=checked, map_snapshot=snapshot, poll_details=metrics
                )
                await record_coverage(session, snapshot, started, self.settings.legacy_address_matching_enabled)
                check_id = check.id
                await session.commit()
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            metrics.update(self.source.metrics, elapsed_ms=round((monotonic() - before) * 1000))
            if dry_run:
                return SyncResult(0, 0, dry_run=True, error=error, metrics=metrics)
            try:
                async with self.session_factory() as session:
                    if check_id and await repo.latest_check_id(session) == check_id:
                        unavailable.discard(self.session_factory)
                        self._next_attempt = 0
                        return SyncResult(len(events), count, metrics=metrics)
                    failure = await repo.record_source_error(session, error, started_at=started, poll_details=metrics)
                    await session.commit()
                failures = failure.consecutive_errors
                delay = min(3600, 600 * 2 ** min(3, failures - 1)) - uniform(1, 30)
                self._next_attempt = max(before + delay, monotonic() + metrics.get("retry_after", 0))
                signals.failed = failures == self.settings.error_alert_threshold
            except Exception:
                unavailable.add(self.session_factory)
                logger.warning("Cannot persist failed calendar check")
            signals.alerts.clear()
            signals.recheck.clear()
            return SyncResult(0, 0, error=error, metrics=metrics)

        unavailable.discard(self.session_factory)
        self._next_attempt = 0
        signals.recovered = bool(previous and previous.consecutive_errors >= self.settings.error_alert_threshold)
        return SyncResult(len(events), count, metrics=metrics)
