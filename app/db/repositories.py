from __future__ import annotations

from collections import defaultdict
from dataclasses import fields
from datetime import date, datetime, timedelta

from sqlalchemy import Row, delete, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload

from app.db.models import (
    AdminLog,
    Broadcast,
    Notification,
    Outage,
    OutageSegment,
    OutageVersion,
    SourceCheck,
    User,
    UserAddress,
    UserZoneSubscription,
)
from app.domain import NotificationType, ParsedEvent, ParsedOutageSegment, SourceCheckStatus
from app.matching.address import parse_user_address
from app.matching.matcher import match_address_to_segment
from app.subscriptions.catalog import ZoneCatalog, segment_zone_options, zone_selection_key
from app.subscriptions.reference import (
    STREET_PREFIX,
    canonical_subscription_term,
    district_equivalent_terms,
    district_subscription_mode,
    district_term_for_mode,
    parse_district_term,
)
from app.subscriptions.zones import normalize_zone_term, segment_subscription_match


async def upsert_user(
    session: AsyncSession,
    *,
    telegram_id: int,
    first_name: str | None,
    username: str | None,
    start_source: str | None = None,
) -> User:
    profile = {"first_name": first_name, "username": username, "is_active": True}
    statement = insert(User).values(telegram_id=telegram_id, start_source=start_source, **profile)
    updates = {**profile, "updated_at": func.now()}
    if start_source is not None:
        updates["start_source"] = func.coalesce(User.start_source, statement.excluded.start_source)
    statement = statement.on_conflict_do_update(
        index_elements=[User.telegram_id], set_=updates
    ).returning(User)
    return (await session.scalars(statement, execution_options={"populate_existing": True})).one()


async def get_user_by_telegram_id(session: AsyncSession, telegram_id: int) -> User | None:
    return await session.scalar(select(User).where(User.telegram_id == telegram_id))


async def update_user_notification_settings(
    session: AsyncSession,
    user: User,
    *,
    reminders_enabled: bool | None = None,
    quiet_hours_start: int | None = None,
    quiet_hours_end: int | None = None,
    update_quiet_hours: bool = False,
) -> User:
    if reminders_enabled is not None:
        user.reminders_enabled = reminders_enabled
    if update_quiet_hours:
        user.quiet_hours_start = quiet_hours_start
        user.quiet_hours_end = quiet_hours_end
    await session.flush()
    return user


async def add_user_address(
    session: AsyncSession,
    *,
    user: User,
    title: str,
    raw_text: str,
) -> UserAddress:
    parsed = parse_user_address(raw_text)
    address = UserAddress(
        user_id=user.id,
        title=title,
        raw_text=parsed.raw_text,
        normalized_text=parsed.normalized_text,
        district=parsed.district,
        locality=parsed.locality,
        street=parsed.street,
        landmark=parsed.landmark,
        confidence=parsed.confidence.value,
    )
    session.add(address)
    await session.flush()
    return address


async def list_user_addresses(session: AsyncSession, telegram_id: int) -> list[UserAddress]:
    result = await session.scalars(
        select(UserAddress)
        .join(User)
        .where(User.telegram_id == telegram_id)
        .order_by(UserAddress.created_at)
    )
    return list(result)


async def delete_user_address(session: AsyncSession, telegram_id: int, address_id: int) -> bool:
    address = await session.scalar(
        select(UserAddress).join(User).where(User.telegram_id == telegram_id, UserAddress.id == address_id)
    )
    if address is None:
        return False
    await session.delete(address)
    return True


async def add_user_zone_subscription(
    session: AsyncSession,
    *,
    user: User,
    display_name: str,
    normalized_name: str | None = None,
) -> tuple[UserZoneSubscription, bool]:
    resolved_name = normalize_zone_term(normalized_name if normalized_name is not None else display_name)
    if resolved_name is None:
        raise ValueError("zone subscription cannot be empty")
    equivalent = district_equivalent_terms(resolved_name)
    existing = await session.scalar(
        select(UserZoneSubscription).where(
            UserZoneSubscription.user_id == user.id,
            UserZoneSubscription.normalized_name.in_(equivalent),
        )
    )
    if existing is not None:
        return existing, False
    subscription = UserZoneSubscription(
        user_id=user.id,
        display_name=display_name.strip()[:255],
        normalized_name=resolved_name,
    )
    session.add(subscription)
    await session.flush()
    return subscription, True


async def toggle_user_district_subscription_mode(
    session: AsyncSession,
    telegram_id: int,
    subscription_id: int,
) -> tuple[UserZoneSubscription, str, bool] | None:
    subscription = await session.scalar(
        select(UserZoneSubscription)
        .join(User)
        .where(User.telegram_id == telegram_id, UserZoneSubscription.id == subscription_id)
    )
    if subscription is None:
        return None
    district_id = parse_district_term(subscription.normalized_name)
    current_mode = district_subscription_mode(subscription.normalized_name)
    if district_id is None or current_mode is None:
        return None
    next_mode = "full" if current_mode == "all" else "all"
    subscription.normalized_name = district_term_for_mode(district_id, next_mode)
    await session.flush()
    return subscription, next_mode, current_mode == "full" and next_mode == "all"


async def set_user_district_subscription_mode_by_key(
    session: AsyncSession,
    telegram_id: int,
    selection_key: str,
    mode: str,
) -> tuple[UserZoneSubscription, bool] | None:
    if mode not in {"all", "full"}:
        raise ValueError("invalid district mode")
    saved = await list_user_zone_subscriptions(session, telegram_id)
    for subscription in saved:
        district_id = parse_district_term(subscription.normalized_name)
        current_mode = district_subscription_mode(subscription.normalized_name)
        if district_id is None or current_mode is None:
            continue
        canonical = canonical_subscription_term(subscription.normalized_name)
        if zone_selection_key(canonical) != selection_key:
            continue
        broadened = current_mode == "full" and mode == "all"
        if current_mode != mode:
            subscription.normalized_name = district_term_for_mode(district_id, mode)
            await session.flush()
        return subscription, broadened
    return None


async def list_user_zone_subscriptions(session: AsyncSession, telegram_id: int) -> list[UserZoneSubscription]:
    result = await session.scalars(
        select(UserZoneSubscription)
        .join(User)
        .where(User.telegram_id == telegram_id)
        .order_by(UserZoneSubscription.display_name)
    )
    return list(result)


async def delete_user_zone_subscription(session: AsyncSession, telegram_id: int, subscription_id: int) -> bool:
    subscription = await session.scalar(
        select(UserZoneSubscription)
        .join(User)
        .where(User.telegram_id == telegram_id, UserZoneSubscription.id == subscription_id)
    )
    if subscription is None:
        return False
    await session.delete(subscription)
    return True


async def list_popular_zone_keys(
    session: AsyncSession,
    *,
    limit: int = 8,
    min_subscribers: int = 2,
) -> list[dict[str, int | str]]:
    """Возвращает агрегированный топ популярных зон среди активных пользователей.

    Объединяет режимы одного района (``district:`` и ``district_full:``) под единым
    каноническим ключом и скрывает единичные личные подписки порогом ``min_subscribers``.
    """
    rows = await session.execute(
        select(
            UserZoneSubscription.normalized_name,
            func.count(func.distinct(UserZoneSubscription.user_id)),
        )
        .join(UserZoneSubscription.user)
        .where(User.is_active.is_(True))
        .group_by(UserZoneSubscription.normalized_name)
    )
    counts_by_canonical: dict[str, int] = defaultdict(int)
    for raw_name, count in rows.all():
        if not isinstance(raw_name, str) or not raw_name:
            continue
        canonical = canonical_subscription_term(raw_name)
        counts_by_canonical[canonical] += int(count)

    ranked = [
        (canonical, total)
        for canonical, total in counts_by_canonical.items()
        if total >= min_subscribers
    ]
    ranked.sort(key=lambda item: (-item[1], item[0]))
    return [
        {
            "key": zone_selection_key(canonical),
            "normalized_name": canonical,
            "subscribers": total,
        }
        for canonical, total in ranked[:limit]
    ]


# Читаем значения в порядке полей ParsedOutageSegment, минуя объекты из кэша сессии.
_CATALOG_SEGMENTS = (
    select(*(getattr(OutageSegment, field.name) for field in fields(ParsedOutageSegment)))
    .where(OutageSegment.status == "active")
    .order_by(OutageSegment.event_date.desc(), OutageSegment.id.desc())
)
_zone_catalog_cache: tuple[tuple[Row, ...], ZoneCatalog] | None = None


async def get_available_zone_catalog(session: AsyncSession) -> ZoneCatalog:
    """Собирает постоянный каталог из справочника мест и активных сохранённых сегментов."""
    global _zone_catalog_cache
    # Парсер может уточнить места без изменения id и segment_hash.
    snapshot = tuple(await session.execute(_CATALOG_SEGMENTS))
    cached = _zone_catalog_cache
    if cached is not None and cached[0] == snapshot:
        return cached[1]
    catalog = ZoneCatalog.with_reference(ParsedOutageSegment(*row) for row in snapshot)
    _zone_catalog_cache = snapshot, catalog
    return catalog


async def list_available_zone_terms(session: AsyncSession) -> list[str]:
    """Обратимо-совместимый список имён из каталога."""
    catalog = await get_available_zone_catalog(session)
    return [entry.normalized_name for entry in catalog.entries]


async def delete_user(session: AsyncSession, telegram_id: int) -> bool:
    result = await session.execute(delete(User).where(User.telegram_id == telegram_id))
    return bool(result.rowcount)


async def get_all_active_users(session: AsyncSession) -> list[User]:
    result = await session.scalars(select(User).where(User.is_active.is_(True)))
    return list(result)


async def upsert_outage_event(session: AsyncSession, event: ParsedEvent) -> tuple[Outage, list[OutageSegment], bool]:
    lookup = (
        select(Outage)
        .where(Outage.external_id == event.external_id)
        .options(selectinload(Outage.segments))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    outage = await session.scalar(lookup)
    created = False
    if outage is None:
        statement = insert(Outage).values(
            external_id=event.external_id,
            title=event.title,
            source_url=event.url,
            rest_url=event.rest_url,
            event_date=event.event_date,
            published_at=event.published_at,
            modified_at=event.modified_at,
            raw_text=event.raw_text,
            content_hash=event.content_hash,
            current_version=1,
        )
        inserted = await session.scalar(
            statement.on_conflict_do_nothing(index_elements=[Outage.external_id]).returning(Outage.id)
        )
        created = inserted is not None
        outage = (await session.scalars(lookup)).one()

    existing_by_hash = {segment.segment_hash: segment for segment in outage.segments}
    incoming = {segment.segment_hash: segment for segment in event.segments}
    outage.published_at = event.published_at
    outage.modified_at = event.modified_at
    outage.source_url = event.url
    outage.rest_url = event.rest_url
    outage.calendar_start = event.calendar_start
    changed = outage.content_hash != event.content_hash
    if not created and changed:
        outage.current_version += 1
        outage.title = event.title
        outage.event_date = event.event_date
        outage.raw_text = event.raw_text
        outage.content_hash = event.content_hash
    if created or changed:
        session.add(
            OutageVersion(
                outage_id=outage.id,
                version=outage.current_version,
                content_hash=event.content_hash,
                raw_text=event.raw_text,
                payload={
                    "title": event.title, "url": event.url, "source": event.source_fields,
                    "preamble": event.schedule_preamble, "date": event.event_date.isoformat(),
                    "segments": [
                        {"hash": item.segment_hash, "zone": item.raw_zone, "locations": item.location_data,
                         "start": item.starts_at.isoformat(), "end": item.ends_at.isoformat() if item.ends_at else None,
                         "duration": item.duration_text}
                        for item in event.segments
                    ],
                },
            )
        )

    multiday = event.last_event_date is not None and event.last_event_date != event.event_date
    for key, segment in existing_by_hash.items():
        if key not in incoming and (event.schedule_complete or segment.event_date != event.event_date or multiday):
            segment.status = "superseded"

    new_or_changed_segments = []
    for key, parsed_segment in incoming.items():
        segment = existing_by_hash.get(key)
        if segment is None:
            segment = _build_segment(outage.id, parsed_segment, outage.current_version)
            session.add(segment)
            new_or_changed_segments.append(segment)
            continue
        # A parser update can refine the matched places without changing the source text.
        previous = segment.location_data
        segment.location_data = parsed_segment.location_data
        segment.raw_zone = parsed_segment.raw_zone
        segment.district = parsed_segment.district
        segment.locality = parsed_segment.locality
        segment.streets = parsed_segment.streets
        segment.landmarks = parsed_segment.landmarks
        if segment.status != "active":
            segment.status = "active"
            segment.version = max(segment.version + 1, outage.current_version)
            new_or_changed_segments.append(segment)
        elif previous != segment.location_data:
            # Re-evaluate newly eligible recipients, retaining delivery history for unchanged terms.
            if previous and previous.get("restrictions") != (segment.location_data or {}).get("restrictions"):
                segment.version += 1
            new_or_changed_segments.append(segment)

    await session.flush()
    return outage, new_or_changed_segments, created


async def find_matching_addresses(
    session: AsyncSession,
    segment: OutageSegment | ParsedOutageSegment,
) -> dict[User, list[UserAddress]]:
    result = await session.scalars(
        select(User)
        .where(User.is_active.is_(True))
        .options(selectinload(User.addresses))
    )
    matches: dict[User, list[UserAddress]] = defaultdict(list)
    parsed_segment = _segment_to_domain(segment)
    for user in result:
        for address in user.addresses:
            normalized = parse_user_address(address.raw_text)
            match = match_address_to_segment(normalized, parsed_segment)
            if match.matched:
                matches[user].append(address)
    return matches


async def find_matching_zone_subscriptions(
    session: AsyncSession,
    segment: OutageSegment | ParsedOutageSegment,
    *,
    user_id: int | None = None,
) -> dict[User, list[UserZoneSubscription]]:
    match = segment_subscription_match(_segment_to_domain(segment))
    term_filters = []
    if match.exact_terms:
        term_filters.append(UserZoneSubscription.normalized_name.in_(sorted(match.exact_terms)))
    for district_id in sorted(match.full_city_districts):
        term_filters.append(UserZoneSubscription.normalized_name.like(f"{STREET_PREFIX}{district_id}:%"))
    if not term_filters:
        return {}
    statement = (
        select(UserZoneSubscription)
        .join(UserZoneSubscription.user)
        .where(
            User.is_active.is_(True),
            or_(*term_filters) if len(term_filters) > 1 else term_filters[0],
        )
        .options(contains_eager(UserZoneSubscription.user))
        .order_by(UserZoneSubscription.user_id, UserZoneSubscription.display_name)
    )
    if user_id is not None:
        statement = statement.where(UserZoneSubscription.user_id == user_id)
    result = await session.scalars(statement)
    matches: dict[User, list[UserZoneSubscription]] = defaultdict(list)
    for subscription in result:
        matches[subscription.user].append(subscription)
    return matches


async def create_notification(
    session: AsyncSession,
    *,
    user_id: int,
    segment_id: int,
    notification_type: NotificationType,
    segment_version: int,
    address_titles: list[str],
    zone_names: list[str],
) -> Notification | None:
    statement = insert(Notification).values(
        user_id=user_id,
        outage_segment_id=segment_id,
        notification_type=notification_type.value,
        segment_version=segment_version,
        address_titles=address_titles,
        zone_names=zone_names,
    )
    return await session.scalar(statement.on_conflict_do_nothing().returning(Notification))


async def active_segments_for_date(session: AsyncSession, target_date: date) -> list[OutageSegment]:
    result = await session.scalars(
        select(OutageSegment)
        .where(OutageSegment.event_date == target_date, OutageSegment.status == "active")
        .options(selectinload(OutageSegment.outage))
    )
    return list(result)


async def saved_card_zones(session: AsyncSession, day: date) -> dict[str, list[dict[str, str]]]:
    segments = await active_segments_for_date(session, day)
    return {
        f"{segment.outage.external_id}-{segment.segment_hash}": segment_zone_options(_segment_to_domain(segment))
        for segment in segments if segment.outage.source == "chechenenergo"
    }


async def user_history(session: AsyncSession, telegram_id: int, limit: int = 10) -> list[Notification]:
    result = await session.scalars(
        select(Notification)
        .join(User)
        .where(User.telegram_id == telegram_id)
        .order_by(Notification.sent_at.desc())
        .limit(limit)
    )
    return list(result)


async def latest_outages(session: AsyncSession, limit: int = 10) -> list[Outage]:
    result = await session.scalars(select(Outage).order_by(Outage.created_at.desc()).limit(limit))
    return list(result)


async def stats(session: AsyncSession) -> dict[str, int]:
    return {
        "users": await session.scalar(select(func.count(User.id))) or 0,
        "addresses": await session.scalar(select(func.count(UserAddress.id))) or 0,
        "outages": await session.scalar(select(func.count(Outage.id))) or 0,
        "segments": await session.scalar(select(func.count(OutageSegment.id))) or 0,
        "notifications": await session.scalar(select(func.count(Notification.id))) or 0,
    }


async def record_source_success(
    session: AsyncSession, *, checked_at: datetime, map_snapshot: dict, started_at: datetime, poll_details: dict
) -> SourceCheck:
    check = SourceCheck(
        status=SourceCheckStatus.SUCCESS.value,
        checked_at=checked_at,
        last_success_at=checked_at,
        consecutive_errors=0,
        map_snapshot=map_snapshot, started_at=started_at, poll_details=poll_details,
    )
    session.add(check)
    await session.flush()
    return check


async def record_source_error(
    session: AsyncSession, error_message: str, *, started_at: datetime, poll_details: dict
) -> SourceCheck:
    last = await last_source_check(session, source="chechenenergo")
    consecutive_errors = (last.consecutive_errors if last else 0) + 1
    last_success_at = last.last_success_at if last else None
    check = SourceCheck(
        status=SourceCheckStatus.ERROR.value,
        checked_at=datetime.now().astimezone(),
        last_success_at=last_success_at,
        error_message=error_message[:4000], started_at=started_at, poll_details=poll_details,
        consecutive_errors=consecutive_errors,
    )
    session.add(check)
    await session.flush()
    return check


async def last_source_check(session: AsyncSession, *, source: str | None = None) -> SourceCheck | None:
    query = select(SourceCheck)
    if source:
        query = query.where(SourceCheck.source == source)
    return await session.scalar(query.order_by(SourceCheck.checked_at.desc(), SourceCheck.id.desc()).limit(1))


async def cleanup_old_data(session: AsyncSession, older_than_days: int = 90) -> None:
    cutoff = datetime.now().astimezone() - timedelta(days=older_than_days)
    log_cutoff = datetime.now().astimezone() - timedelta(days=min(older_than_days, 30))
    await session.execute(delete(Notification).where(Notification.created_at < cutoff))
    await session.execute(delete(OutageVersion).where(OutageVersion.created_at < cutoff))
    await session.execute(delete(SourceCheck).where(SourceCheck.created_at < cutoff))
    await session.execute(delete(Outage).where(Outage.created_at < cutoff, Outage.event_date < cutoff.date()))
    await session.execute(delete(AdminLog).where(AdminLog.created_at < log_cutoff))


async def create_broadcast(session: AsyncSession, admin_telegram_id: int, text: str) -> Broadcast:
    broadcast = Broadcast(admin_telegram_id=admin_telegram_id, text=text)
    session.add(broadcast)
    await session.flush()
    return broadcast


def _build_segment(
    outage_id: int,
    parsed_segment: ParsedOutageSegment,
    version: int,
) -> OutageSegment:
    return OutageSegment(
        outage_id=outage_id,
        event_date=parsed_segment.event_date,
        starts_at=parsed_segment.starts_at,
        ends_at=parsed_segment.ends_at,
        duration_text=parsed_segment.duration_text,
        raw_zone=parsed_segment.raw_zone,
        normalized_zone=parsed_segment.normalized_zone,
        district=parsed_segment.district,
        locality=parsed_segment.locality,
        streets=parsed_segment.streets,
        landmarks=parsed_segment.landmarks,
        segment_hash=parsed_segment.segment_hash,
        location_data=parsed_segment.location_data,
        version=version,
    )


def _segment_to_domain(segment: OutageSegment | ParsedOutageSegment) -> ParsedOutageSegment:
    if isinstance(segment, ParsedOutageSegment):
        return segment
    return ParsedOutageSegment(
        event_date=segment.event_date,
        starts_at=segment.starts_at,
        ends_at=segment.ends_at,
        duration_text=segment.duration_text,
        raw_zone=segment.raw_zone,
        normalized_zone=segment.normalized_zone,
        district=segment.district,
        locality=segment.locality,
        streets=segment.streets,
        landmarks=segment.landmarks,
        segment_hash=segment.segment_hash,
        location_data=getattr(segment, "location_data", None),
    )


async def schedule_outages(session: AsyncSession, start: date, end: date) -> list[Outage]:
    return list(await session.scalars(
        select(Outage)
        .where(Outage.source == "chechenenergo", Outage.event_date.between(start, end))
        .options(selectinload(Outage.segments))
    ))


async def confirmed_segments(session: AsyncSession, versions: dict) -> list[OutageSegment]:
    if not versions:
        return []
    rows = await session.scalars(
        select(OutageSegment)
        .where(OutageSegment.id.in_([int(key) for key in versions]), OutageSegment.status == "active")
        .order_by(OutageSegment.event_date, OutageSegment.starts_at, OutageSegment.id)
    )
    return [s for s in rows if s.location_data and versions.get(str(s.id), {}).get("version") == s.version]


async def last_deliveries(session: AsyncSession, copies: list) -> dict[int, datetime]:
    if not copies:
        return {}
    result = await session.execute(
        select(Notification.user_id, func.max(Notification.sent_at))
        .where(tuple_(Notification.outage_segment_id, Notification.segment_version).in_(copies))
        .group_by(Notification.user_id)
    )
    return dict(result.all())


async def latest_check_id(session: AsyncSession) -> int | None:
    return await session.scalar(
        select(SourceCheck.id).where(SourceCheck.source == "chechenenergo")
        .order_by(SourceCheck.checked_at.desc(), SourceCheck.id.desc()).limit(1)
    )
