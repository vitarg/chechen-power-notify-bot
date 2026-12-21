"""Review a specific unavailable segment. A disappearance alone never authorizes sending."""

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db import repositories as repo
from app.db.models import Outage
from app.services.delivery import load_sources, recipients
from app.services.digests import Source, decide
from app.services.schedule import fresh_snapshot, interval_bounds, unavailable


async def review(session, delivery, external_id, kind, *, confirmation=None):
    if delivery.factory in unavailable or kind not in ("unavailable", "cancelled"):
        return []
    outage = await session.scalar(
        select(Outage).where(Outage.external_id == external_id).options(selectinload(Outage.segments)).with_for_update()
    )
    now = delivery.now()
    check = await repo.last_source_check(session, source="chechenenergo")
    snapshot = fresh_snapshot(check, now)
    if not snapshot or not outage or not outage.confirmed_at or outage.pause_reason not in ("missing", "cancellation"):
        return []
    sources = await load_sources(session, snapshot)
    entries = []
    for segment in outage.segments:
        if segment.status != "active" or not segment.location_data or interval_bounds(segment, now.tzinfo)[1] <= now:
            continue
        if segment.decision and segment.decision["kind"] in (kind, "cancelled"):
            continue
        pair = [segment.id, segment.version]
        if any(pair in source.copies for source in sources if not source.decision):
            continue
        identity = dict(
            external_id=external_id,
            segment=segment.id,
            version=segment.version,
            revision=outage.current_version,
            confirmed=outage.confirmed_at.isoformat(),
            kind=kind,
        )
        if confirmation:
            if confirmation["identity"] == identity:
                segment.decision = {
                    **identity,
                    "at": now.isoformat(),
                    "admin": confirmation["admin"],
                    "basis": confirmation["basis"],
                }
                return [identity]
            continue
        candidate = Source(segment, external_id, outage.current_version, "", [pair], identity)
        proposed = [s for s in sources if not s.decision] + [candidate]
        count = 0
        async for user, history, archive, known in recipients(session):
            result = decide(
                user, proposed, history, archive, known, now, delivery.settings.legacy_address_matching_enabled
            )
            count += any(p.get("decision") == identity for p in result.deferred) or any(
                p.get("decision") == identity for m in result.messages for p in m.parts
            )
        entries.append((identity, segment, outage.source_url, count))
    return entries
