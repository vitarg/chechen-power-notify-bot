"""Personal schedule projection and comparison with what Telegram actually accepted."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import groupby
from textwrap import shorten
from urllib.parse import quote, urlencode

from app.db.models import OutageSegment
from app.db.repositories import _segment_to_domain
from app.domain import NotificationType, ParsedOutageSegment
from app.matching.address import parse_user_address
from app.matching.matcher import match_address_to_segment
from app.services.messages import format_date
from app.services.notification_prefs import is_silent_delivery, quiet_until, reminder_time
from app.services.schedule import interval_bounds
from app.sources.links import validated_source_url
from app.subscriptions.reference import canonical_subscription_term, parse_district_term, parse_street_term
from app.subscriptions.zones import segment_subscription_match


@dataclass
class Source:
    segment: ParsedOutageSegment | OutageSegment
    external_id: str
    revision: int
    url: str
    copies: list
    decision: dict | None = None


@dataclass
class Digest:
    parts: list[dict]
    text: str
    silent: bool


@dataclass
class Result:
    messages: list[Digest] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    deferred: list[dict] = field(default_factory=list)
    deadlines: list[datetime] = field(default_factory=list)


def _identity(*values):
    return sha256(repr(values).encode()).hexdigest()


def _normalized(text):
    # List order, whitespace and punctuation do not change a person's plan.
    return sorted(re.findall(r"[\w]+(?:[-/]\w+)*", text.lower().replace("ё", "е")))


def _chunks(detail, size=1200):
    while len(detail) > size:
        cut = detail.rfind(",", 0, size)
        if cut < 1:
            cut = detail.rfind(" ", 0, size)
        if cut < 1:
            cut = size
        yield detail[:cut]
        detail = detail[cut:].lstrip(", ")
    yield detail


def _matches(user, segment, legacy):
    match = segment_subscription_match(segment)
    matches = [z for z in user.zone_subscriptions if match.matches(z.normalized_name)]
    for z in matches:
        term = z.normalized_name
        district = parse_district_term(term)
        reason = match.reason_for(term) or ""
        if district and district not in match.coverage["fullDistrictIds"]:
            reason = f"{reason}. {segment.raw_zone}"
        if not reason:
            reason = segment.location_data.get("restrictions", "")
        if not district and not parse_street_term(term):
            # Preserve local street/house limits without copying unrelated sections of a notice.
            name = z.display_name.split(" (")[0].lower()
            for clause in re.split(r"[;\n]", segment.raw_zone):
                if name in clause.lower() and re.search(r"частич|часть|\bул\.|\bдом|\bд\.\s*\d", clause, re.I):
                    reason = ", ".join(filter(None, (clause.strip(), reason)))
                    break
        yield term, z.display_name, reason, z
    if legacy:
        for address in user.addresses:
            if match_address_to_segment(parse_user_address(address.raw_text), segment).matched:
                yield f"address:{address.id}", address.title, segment.raw_zone, None


def project(user, sources, now, known, legacy=False):
    plans = {}
    for source in sources:
        segment = _segment_to_domain(source.segment)
        begin, finish = interval_bounds(segment, now.tzinfo)
        for term, name, reason, sub in _matches(user, segment, legacy):
            place = canonical_subscription_term(term)
            backfill = bool(sub and any(tuple(pair) in known.get(sub.known_check_id, ()) for pair in source.copies))
            if (
                sub
                and sub.previous_mode == "full"
                and parse_district_term(term) in segment.location_data["coverage"]["fullDistrictIds"]
            ):
                backfill = False
            for detail in _chunks(reason):
                key = _identity(
                    place, begin.isoformat(), finish.isoformat(), segment.duration_text, _normalized(detail)
                )
                part = plans.setdefault(
                    key,
                    {
                        "key": key,
                        "place": place,
                        "term": term,
                        "name": name,
                        "detail": detail,
                        "day": str(begin.date()),
                        "start": begin.isoformat(),
                        "end": finish.isoformat(),
                        "duration": segment.duration_text,
                        "sources": {},
                        "copies": [],
                        "links": [],
                        "backfill": backfill,
                        "decision": source.decision,
                        "subscription": sub.id if sub else None,
                        "raw": _identity(_normalized(segment.raw_zone)),
                    },
                )
                part["backfill"] |= backfill
                part["sources"][source.external_id] = source.revision
                part["copies"].extend(pair for pair in source.copies if pair not in part["copies"])
                if url := validated_source_url(source.url):
                    if url not in part["links"]:
                        part["links"].append(url)
                if not source.decision:
                    part["decision"] = None
    return plans


def accepted_state(history):
    state = {}
    for row in history:
        if row.status != "sent" or row.notification_type == "broadcast":
            continue
        for part in row.parts:
            for key in part.get("replaces", []):
                state.pop(key, None)
            for old in part.get("before", []):
                state.pop(old["key"], None)
            if part["kind"] in ("removed", "cancelled", "prior"):
                state.pop(part["key"], None)
            else:
                state[part["key"]] = (part, row.accepted_at)
    return state


def _still_subscribed(part, user):
    return any(
        z.normalized_name == part["term"]
        or (part["detail"] == "весь район" and canonical_subscription_term(z.normalized_name) == part["place"])
        for z in user.zone_subscriptions
    ) or any(part["term"] == f"address:{a.id}" for a in user.addresses)


def _snapshot(part):
    return {k: v for k, v in part.items() if k not in ("before", "kind", "target", "target_keys", "targets", "due")}


def _related(a, b):
    return a["place"] == b["place"] and not a["sources"].keys().isdisjoint(b["sources"])


def _groups(plans):
    groups = []
    latest = None
    for part in plans:
        start = datetime.fromisoformat(part["start"])
        if latest is None or start - latest >= timedelta(hours=6):
            groups.append([])
        groups[-1].append(part)
        # Delivery expires at the earliest estimated end, the gap starts at the latest.
        end = datetime.fromisoformat(part["end"])
        if part["duration"]:
            end = (
                start + timedelta(hours=2)
                if part["duration"] == "1,5–2 часа"
                else datetime.max.replace(tzinfo=start.tzinfo)
            )
        latest = max(latest, end) if latest else end
    return groups


@dataclass
class ReminderHistory:
    closed: set[str]
    used: dict = field(default_factory=lambda: defaultdict(set))
    consumed: set[str] = field(default_factory=set)
    continuations: dict = field(default_factory=lambda: defaultdict(set))

    def record(self, part):
        if target := part.get("target"):
            day = part["day"]
            if target == day:  # Fixed 08:00 reminders from the previous release.
                self.closed.add(day)
            else:
                self.used[day].add(target)
                self.consumed.update(part.get("target_keys", ()))
                self.continuations[target, part["due"]].update(part.get("targets", ()))
        # A move within the day keeps the original reminder, even after several edits.
        if part.get("split_from") in self.consumed or any(
            old["day"] == part["day"] and old["key"] in self.consumed for old in part.get("before", ())
        ):
            self.consumed.add(part["key"])


def _reminders(user, current, accepted, uncertain, history, now, result):
    if not user.reminders_enabled:
        return
    plans = sorted((p for p in current.values() if not p["decision"]), key=lambda p: p["start"])
    for day, rows in groupby(plans, lambda p: p["day"]):
        if day in history.closed or day < str(now.date()):
            continue
        daily = list(rows)
        for index, group in enumerate(_groups(daily)[:2]):
            target = group[0]["start"]
            start = datetime.fromisoformat(target)
            due = reminder_time(user, start)
            if not due or now > due + timedelta(minutes=10) or start - now < timedelta(minutes=15):
                continue
            keys = {p["key"] for p in group}
            continuation = history.continuations.get((target, due.isoformat()))
            if not continuation and (
                len(history.used[day]) >= 2 or target in history.used[day] or history.consumed.intersection(keys)
            ):
                continue
            eligible = []
            for part in group if index else daily:
                key = part["key"]
                if key not in accepted or key in uncertain or (continuation and key not in continuation):
                    continue
                old, last = accepted[key]
                if old["kind"] == "unavailable" or last > due - timedelta(hours=4):
                    continue
                eligible.append(part)
            # Later groups are context, never a reason to send an earlier reminder on their own.
            if not eligible or (not continuation and not any(p["key"] in keys for p in eligible)):
                continue
            if now < due:
                result.deadlines.append(due)
            elif not quiet_until(user, now):
                target_keys = sorted(keys)
                for part in eligible:
                    yield part["key"], dict(part, target=target, target_keys=target_keys, due=due.isoformat())


def decide(user, sources, history, archive, known, now, legacy=False):
    result = Result()
    if not user.is_active:
        return result
    current = project(user, sources, now, known, legacy)
    accepted = accepted_state(history)
    previous = {k: p for k, (p, _) in accepted.items() if _still_subscribed(p, user)}
    archived = {(r.outage_segment_id, r.segment_version) for r in archive}
    reminders = ReminderHistory({str(r.event_date) for r in archive if r.notification_type == "reminder"})
    blocked = {}
    for row in history:
        if row.notification_type == "broadcast" or row.status == "eligible":
            continue
        for p in row.parts:
            if row.status in ("unknown", "sending", "sent"):
                reminders.record(p)
            token = action_key(p)
            if row.status in ("unknown", "sending", "failed", "retry"):
                blocked[token] = row
            elif row.status == "sent":
                blocked.pop(token, None)
    # A reply may have been lost. Do not describe the superseded text as the last known schedule.
    uncertain = {
        old["key"]
        for row in history
        if row.status in ("unknown", "sending")
        for p in row.parts
        for old in p.get("before", [])
    }
    due = dict(_reminders(user, current, accepted, uncertain, reminders, now, result))
    ready = defaultdict(list)
    pause = quiet_until(user, now)

    def offer(part, kind, before=()):
        part = dict(part, kind=kind, before=[_snapshot(p) for p in before if p["key"] not in uncertain])
        if kind == "update" and before and not part["before"]:
            part["kind"] = "initial"
            part["replaces"] = [p["key"] for p in before]
        block = blocked.get(action_key(part))
        if block and (block.status != "retry" or block.retry_at > now):
            result.skipped[block.status] += 1
            if block.retry_at:
                result.deadlines.append(block.retry_at)
            return
        backfill = kind == "backfill"
        start = datetime.fromisoformat(part["start"])
        if pause:
            urgent = any(
                datetime.fromisoformat(p["end"]) > now
                and datetime.fromisoformat(p["start"]) < pause + timedelta(hours=1)
                for p in (part, *before)
            )
            if not urgent:
                result.deadlines.append(pause)
                result.deferred.append(part)
                return
        elif backfill and user.collect_until and now < user.collect_until and start >= now + timedelta(hours=1):
            result.deadlines.append(user.collect_until)
            result.skipped["collecting"] += 1
            return
        silent = backfill or is_silent_delivery(user, None, NotificationType.INITIAL, now)
        ready[silent].append(part)

    absent = {k: p for k, p in previous.items() if k not in current}
    live = [s for s in sources if not s.decision]
    for key, part in current.items():
        old = previous.get(key)
        expired = datetime.fromisoformat(part["end"]) <= now
        if decision := part["decision"]:
            if old and not expired and old["kind"] != decision["kind"]:
                offer(part, decision["kind"])
            continue
        if old:
            if expired:
                continue
            if old["kind"] == "unavailable":
                offer(part, "confirmed")
            elif key in due:
                offer(due[key], "reminder")
            else:
                result.skipped["already_sent"] += 1
            continue
        before = [p for p in absent.values() if _related(part, p)]
        if expired and not any(datetime.fromisoformat(p["end"]) > now for p in before):
            result.skipped["expired"] += 1
            continue
        if before:
            if part["backfill"] and all(p["subscription"] != part["subscription"] for p in before):
                offer(dict(part, replaces=[p["key"] for p in before]), "backfill")
            else:
                offer(part, "update", before)
            for p in before:
                absent.pop(p["key"])
        elif key in accepted or any(tuple(pair) in archived for pair in part["copies"]):
            result.skipped["already_sent"] += 1
        else:
            split = [p for p in previous.values() if p["key"] not in current and _related(part, p)]
            # Only the first row of a split carries the old text, but all inherit its used reminder.
            for old in split:
                if old["day"] == part["day"] and old["key"] in reminders.consumed:
                    part = dict(part, split_from=old["key"])
                    break
            offer(part, "backfill" if part["backfill"] else "update" if split else "initial")

    for part in absent.values():
        if datetime.fromisoformat(part["end"]) <= now:
            continue
        replacements = [
            s for s in live if s.external_id in part["sources"] and s.revision > part["sources"][s.external_id]
        ]
        if not replacements or not set(part["sources"]).issubset({s.external_id for s in live}):
            continue
        if any(_related(part, p) for p in current.values()):
            continue
        # A parser change or punctuation alone is not evidence of removal.
        restrictions = " ".join(s.segment.location_data["restrictions"] for s in replacements).lower()
        excluded = part["term"].split(":")[-1] in restrictions
        if not restrictions and any(_identity(_normalized(s.segment.raw_zone)) == part["raw"] for s in replacements):
            continue
        district = parse_district_term(part["term"])
        if excluded:
            explanation = "Место исключено из графика"
        elif district and any(
            district in s.segment.location_data["coverage"]["partialDistrictIds"] for s in replacements
        ):
            explanation = "Теперь указана только часть района"
        else:
            explanation = "Место больше не указано в графике"
        offer(dict(_snapshot(part), explanation=explanation), "removed")

    for silent, parts in ready.items():
        messages = list(render(parts, silent, now))
        # Persist the group once per Telegram request. Continuations may show only outstanding rows.
        for message in messages:
            saved = set()
            for p in message.parts:
                if not (target := p.get("target")):
                    continue
                if target in saved:
                    del p["target_keys"]
                elif len(messages) > 1:
                    p["targets"] = [item["key"] for item in parts if item.get("target") == target]
                saved.add(target)
        result.messages.extend(messages)
    result.messages.sort(key=lambda m: all(p["kind"] in ("initial", "backfill", "reminder") for p in m.parts))
    return result


def action_key(part):
    kind = part["kind"]
    if kind in ("initial", "update", "backfill", "confirmed"):
        kind = "plan"
    return part["key"], kind, part.get("target")


_LABELS = {
    "initial": "Планируют отключение света",
    "backfill": "Планируют отключение света",
    "reminder": "Напоминаем о работах",
    "update": "Изменился график",
    "prior": "Изменился график. Раньше планировали",
    "confirmed": "График подтверждён",
    "cancelled": "Чеченэнерго отменило работы",
    "unavailable": "Не удалось проверить график. Подтверждения отмены нет",
}


def _when(part, now=None):
    start, end = map(datetime.fromisoformat, (part["start"], part["end"]))
    day = format_date(start.date())
    if now and start.date() == now.date():
        day = "Сегодня, " + day
    elif now and start.date() == now.date() + timedelta(days=1):
        day = "Завтра, " + day
    if part["duration"]:
        return f"{day} · с {start:%H:%M} примерно на {part['duration']}"
    if end.date() != start.date():
        return f"{day} {start:%H:%M} – {format_date(end.date())} {end:%H:%M}"
    return f"{day} · {start:%H:%M}–{end:%H:%M}"


def share_url(parts: list[dict], sources: list[Source]) -> str | None:
    # Several subscriptions (including private address labels) can match one public notice.
    published = {
        tuple(pair): source.segment
        for source in sources if not source.decision
        for pair in source.copies
    }
    notices = {}
    for part in parts:
        if part["kind"] not in ("initial", "backfill", "reminder", "update", "confirmed"):
            continue
        for pair in part["copies"]:
            if segment := published.get(tuple(pair)):
                notices[segment.segment_hash] = (part, segment)
    if not notices:
        return None

    rows = sorted(notices.values(), key=lambda row: row[0]["start"])
    first, segment = rows[0]
    url = f"https://net-sveta.ru/?date={first['day']}"
    if len(rows) == 1:
        url += f"&notice={segment.segment_hash[-12:]}"
    heading = "Плановое отключение света" if len(rows) == 1 else "Плановые отключения света"
    lines = []
    for part, segment in rows:
        area = segment.raw_zone
        data = segment.location_data or {}
        restrictions = data.get("restrictions")
        if restrictions and restrictions not in area:
            area += f" · {restrictions}"
        if data.get("coverage", {}).get("partialDistrictIds") and not re.search(r"\bчаст", area, re.I):
            area = "Частично · " + area
        # Bound the encoded button URL without cutting off an interval or either link.
        line = f"{_when(part)} МСК\n{shorten(area, width=200, placeholder='…')}"
        if lines and len("\n\n".join([*lines, line])) > 240:
            lines.append(f"Ещё отключений: {len(rows) - len(lines)}")
            break
        lines.append(line)
    body = "\n\n".join(lines)
    text = f"{heading}\n{body}\n\nУведомления: https://t.me/chechen_energy_notify_bot?start=share"
    return "https://t.me/share/url?" + urlencode({"url": url, "text": text}, quote_via=quote)


def _where(part):
    return part["name"] + (f" ({part['detail']})" if part["detail"] else "")


def _label(part, now):
    if part["kind"] == "removed":
        return part["explanation"]
    label = _LABELS[part["kind"]]
    if part["kind"] in ("initial", "backfill") and datetime.fromisoformat(part["start"]) <= now:
        return "Получили график с опозданием. По плану работы уже идут"
    return label


def _text(parts, now):
    lines = []
    for label, group in groupby(parts, lambda p: _label(p, now)):
        rows = list(group)
        lines.append(label)
        before = [p for row in rows for p in row["before"]]
        if before:
            lines.append("Было")
            lines.extend(_when(p, now) + " · " + _where(p) for p in before)
            lines.append("Стало")
        for interval, places in groupby(rows, lambda p: _when(p, now)):
            places = list(places)
            streets = {street[0] for p in places if (street := parse_street_term(p["term"]))}
            # A street match already names its district. Keep distinct partial restrictions visible.
            labels = [
                _where(p)
                for p in places
                if parse_district_term(p["term"]) not in streets or p["detail"] != "весь район"
            ]
            lines.append(interval + " · " + "; ".join(labels))
    lines.append("Чеченэнерго · МСК")
    links = dict.fromkeys(url for p in parts for url in p["links"])
    return "\n".join([*lines, *links])


def render(parts, silent, now):
    parts.sort(key=lambda p: (p["kind"] in ("initial", "backfill", "reminder"), p["start"], p["end"], p["name"]))
    rows = []
    for part in parts:
        # Split a many-to-one change on whole old rows. Each accepted piece retires only what it showed.
        while part["before"] and len(_text([part], now)) > 4096:
            old = part["before"].pop(0)
            rows.append(dict(old, kind="prior", before=[], links=[]))
        while part["links"] and len(_text([part], now)) > 4096:
            part["links"].pop()
        rows.append(part)
    batch = []
    for part in rows:
        if batch and len(_text([*batch, part], now)) > 4096:
            yield Digest(batch, _text(batch, now), silent)
            batch = []
        batch.append(part)
    if batch:
        yield Digest(batch, _text(batch, now), silent)
