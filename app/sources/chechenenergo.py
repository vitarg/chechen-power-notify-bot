from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from app.domain import ParsedEvent, ParsedOutageSegment
from app.sources.links import validated_source_url
from app.utils.text import comparable_name, normalize_text, split_csv_like, stable_hash

TIME_RE = re.compile(
    r"\b[сc]\s*(?P<start>[01]?\d|2[0-3])[.:](?P<start_min>[0-5]\d)\s*"
    r"(?:(?:до|[-–—])\s*(?P<end>[01]?\d|2[0-3])[.:](?P<end_min>[0-5]\d)(?!\d)"
    r"|на\s+(?P<duration>(?:полтора|1[,.]5)\s*[-–—]\s*(?:два|2)\s+часа)\b)",
    re.IGNORECASE,
)
_TIME_HINT = re.compile(r"(?<![\w.])\d{1,2}[:.]\d{2}(?![\d.])")
_EXCEPTION = re.compile(r"\b(?:кроме|исключая|за исключением)\b", re.I)
_ADDRESS_LIST = re.compile(r"\b(?:улицы|переулки|дома|мкд)\s*:[^;]*", re.I)
DISTRICT_RE = re.compile(r"(?P<district>[А-Яа-яЁё\-\s]+?район)\b")
LOCALITY_RE = re.compile(
    r"(?:част(?:ь|ично)\s+)?\b(?:г\.|с\.|пос\.|город(?:а|е)?\s+)\s*(?P<locality>[А-Яа-яЁё\-\s]+?)(?=[:;,)]|$)"
)
SETTLEMENT_RE = re.compile(
    r"\b(?:г|с|пос|п|ст|х)\.\s*(?P<locality>[А-Яа-яЁё\- ]+?)(?=\s*[:;,()]|$)"
)
STREET_MARKER_RE = re.compile(r"(?:улицы|ул\.|пер-ки|пер\.|пр\.|б-р)", re.IGNORECASE)
NOTICE_TITLE_DATE = re.compile(r"ограничени[ея]\s+(?:на\s+)?(\d{1,2}\.\d{1,2}\.\d{4})", re.IGNORECASE)
_CYRILLIC_RE = re.compile(r"[а-яё]", re.IGNORECASE)
_RESIDENTIAL_PREFIX_RE = re.compile(
    r"^(?:гор\.|городок\b|жилгородок\b|мкр\.|микрорайон\b|пос\.|п\.|снт\b|днт\b)",
    re.IGNORECASE,
)
_LANDMARK_HOUSE_RE = re.compile(
    r"^(?:д|дом|дома|домов|кв|корп|стр|лит)\.?\s*(?:\d|no\b|№)"
    r"|\b(?:мкд|частн\w*\s+сектор\w*|нечетн\w*|четн\w*|сторон[аыуе]|"
    r"прилегающ\w*|близлежащ\w*|частично|полностью|и\s+др|и\s+т\s*\.?\s*д|"
    r"а\s+также|кроме|исключая|весь|вся|все)\b",
    re.IGNORECASE,
)
_LANDMARK_TECH_RE = re.compile(
    r"(?<![а-яё])(?:тп|ктп|зтп|бктп|ртп|гтп|рп|црп|пс|вл|кл|лэп|ф)(?:[-\s]*\d+|\b)"
    r"|\b(?:фидер\w*|подстанц\w*|трансформатор\w*|ячейк\w*|сзо|сзто|"
    r"котельн\w*|водозабор\w*|водонапорн\w*|насосн\w*|очистн\w*|"
    r"газораспред\w*|грс|агзс|азс|кв|квт)\b",
    re.IGNORECASE,
)
_LANDMARK_FACILITY_RE = re.compile(
    r"\b(?:школ\w*|сош|моу|мбоу|гимназ\w*|лице[йяю]\w*|детск\w*\s+сад\w*|"
    r"детсад\w*|доу|мбдоу|садик\w*|больниц\w*|поликлиник\w*|црб|фап|амбулатор\w*|"
    r"мечет\w*|администрац\w*|мчс|омвд|ровд|увд|мвд|прокуратур\w*|военкомат\w*|"
    r"почт\w*|аптек\w*|магазин\w*|рынок|рынк\w*|баз[аыуе]|склад\w*|завод\w*|"
    r"цех\w*|ферм\w*|тц|дк|клуб\w*|колледж\w*|училищ\w*|институт\w*|"
    r"университет\w*|стадион\w*)\b",
    re.IGNORECASE,
)
_LANDMARK_SENTENCE_RE = re.compile(
    r"\b(?:останут\w*|запитан\w*|подключ\w*|отключен\w*|ограничен\w*|проведен\w*|"
    r"ремонтн\w*|работ\w*|абонент\w*|потребител\w*|электроэнерг\w*|энергоснабж\w*|"
    r"подач\w*|связи|будет|будут|возможн\w*|указан\w*|напряжен\w*|линии|кабел\w*|"
    r"опор\w*|без\s+свет\w*)\b",
    re.IGNORECASE,
)


_NEGATIVE = re.compile(
    r"\b(?:отмен\w*|откладыва\w*|перенес\w*|не\s+(?:буд\w*|планиру\w*|отключ\w*|затрон\w*|состо\w*)|"
    r"без\s+отключ\w*|отключени[ея]\s+нет)\b", re.I
)


class ChechenenergoClient:
    def __init__(
        self,
        api_url: str,
        *,
        timeout: float = 15.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_url = api_url
        self.timeout = timeout
        self._client = client
        self.metrics = {}

    async def fetch_events(self, start_date: date, end_date: date) -> list[ParsedEvent]:
        self.metrics = {"pages": 0, "cards": 0, "ids": {}}
        close_client = False
        client = self._client
        if client is None:
            client = httpx.AsyncClient(timeout=self.timeout, follow_redirects=True)
            close_client = True

        try:
            async with asyncio.timeout(60):
                return await self._fetch_events(client, start_date, end_date)
        finally:
            if close_client:
                await client.aclose()

    async def _fetch_events(
        self,
        client: httpx.AsyncClient,
        start_date: date,
        end_date: date,
    ) -> list[ParsedEvent]:
        page = 1
        events: list[ParsedEvent] = []
        seen_ids: set[str] = set()
        expected_counts = None
        while True:
            self.metrics["pages"] += 1
            response = await client.get(
                self.api_url, timeout=self.timeout,
                params={
                    "start_date": start_date.isoformat(),
                    "end_date": end_date.isoformat(),
                    "per_page": 50,
                    "page": page,
                },
            )
            if response.is_error and (retry := response.headers.get("Retry-After")):
                try:
                    wait = int(retry) if retry.isdecimal() else (
                        parsedate_to_datetime(retry) - datetime.now(UTC)
                    ).total_seconds()
                    self.metrics["retry_after"] = max(0, wait)
                except (TypeError, ValueError, OverflowError):
                    pass
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
                raise ValueError("Calendar response is missing its event list")
            raw_events = payload["events"]
            total = _count(payload.get("total"))
            pages = _count(payload.get("total_pages"))
            if total is None or pages is None or pages > 20 or (pages == 0 and total):
                raise ValueError("Invalid or missing calendar totals")
            if expected_counts is not None and expected_counts != (total, pages):
                raise ValueError("Calendar totals changed during pagination")
            expected_counts = (total, pages)
            self.metrics.update(total=total, total_pages=pages)
            for name, count in (("X-TEC-Total", total), ("X-TEC-TotalPages", pages),
                                ("X-TEC-Total-Pages", pages), ("X-TEC-Page", page)):
                if name in response.headers and _count(response.headers[name]) != count:
                    raise ValueError("Contradictory calendar headers")
            links = [payload[name] for name in ("next_rest_url", "next_url", "next") if name in payload]
            if "next" in response.links:
                links.append(response.links["next"].get("url"))
            for link in links:
                if not link and page < pages:
                    raise ValueError("Missing calendar continuation")
                if link and (page >= pages or httpx.URL(link).params.get("page") != str(page + 1)):
                    raise ValueError("Unexpected calendar continuation")
            if not raw_events and (total or pages > 1):
                raise ValueError("Calendar page is unexpectedly empty")
            for raw in raw_events:
                value = raw.get("id") if isinstance(raw, dict) else None
                if type(value) not in (str, int) or not value:
                    raise ValueError("Invalid calendar ID")
                event_id = str(value).strip()
                if not event_id or event_id in seen_ids:
                    raise ValueError("Calendar returned an invalid or repeated event ID")
                seen_ids.add(event_id)
                raw["id"] = event_id
                info = {k: raw.get(k) for k in (
                    "start_date", "end_date", "start_date_details", "end_date_details",
                    "date_utc", "date", "modified_utc", "modified", "url",
                )}
                self.metrics["ids"][event_id] = info
                try:
                    if not html_to_text(str(raw.get("description") or "")) and raw.get("url"):
                        self.metrics["cards"] += 1
                        raw["description"] = await fetch_detail_description(client, str(raw["url"]))
                    event = parse_event_payload(raw)
                except (httpx.TimeoutException, TimeoutError):
                    raise
                except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
                    try:
                        event = parse_event_payload({**raw, "description": ""})
                    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                        event = ParsedEvent(event_id, "", "", None, None, None, start_date, "", "",
                                            last_event_date=end_date, problem="unknown_date")
                    if not event.problem or event.problem == "incomplete":
                        event = replace(event, problem=type(exc).__name__)
                info["quality"] = event.problem or "confirmed"
                info["work_date"] = str(event.event_date) if event.problem != "unknown_date" else None
                events.append(event)
            if page >= pages:
                break
            page += 1
        if total != len(events):
            raise ValueError("Calendar response does not contain all announced events")
        return events


def parse_event_payload(payload: dict[str, Any]) -> ParsedEvent:
    external_id = str(payload["id"])
    title = str(payload.get("title") or "")
    url = str(payload.get("url") or "")
    rest_url = payload.get("rest_url")
    raw_description = str(payload.get("description") or "")
    raw_text = html_to_text(raw_description)
    calendar_start = event_date = _parse_event_date(payload)
    last_event_date = _last_event_date(payload, event_date)
    if last_event_date == event_date and (match := NOTICE_TITLE_DATE.fullmatch(unescape(title).strip())):
        try:
            event_date = last_event_date = datetime.strptime(match[1], "%d.%m.%Y").date()
        except ValueError:
            pass  # An invalid title date cannot override the calendar.
    fields = {k: payload.get(k) for k in ("start_date", "end_date", "start_date_details", "end_date_details",
                                         "date_utc", "date", "modified_utc", "modified", "description", "timezone")}
    segments, complete, preamble = _parse_schedule(event_date, raw_text)
    problem = None
    if _NEGATIVE.search((title + " " + raw_text).replace("ё", "е")):
        problem = "cancellation"
    elif last_event_date != event_date or not complete or _TIME_HINT.search(title):
        problem = "incomplete"
    if problem:
        segments, complete = [], False
    else:
        from app.subscriptions.zones import resolve_locations

        segments = [resolve_locations(segment, title, preamble) for segment in segments]
    revision = [title, raw_description, fields["start_date"], fields["start_date_details"],
                fields["end_date"], fields["end_date_details"],
                [(s.segment_hash, s.location_data) for s in segments]]
    content_hash = hashlib.sha256(json.dumps(revision, sort_keys=True).encode()).hexdigest()
    return ParsedEvent(
        external_id=external_id,
        title=title,
        url=url,
        rest_url=str(rest_url) if rest_url else None,
        published_at=_timestamp(payload, "date"),
        modified_at=_timestamp(payload, "modified"),
        calendar_start=calendar_start, source_fields=fields, problem=problem,
        event_date=event_date,
        raw_text=raw_text,
        content_hash=content_hash,
        segments=segments,
        last_event_date=last_event_date,
        schedule_complete=complete,
        schedule_preamble=preamble,
    )


async def fetch_detail_description(client: httpx.AsyncClient, url: str) -> str:
    for _ in range(6):
        url = validated_source_url(url)
        if not url:
            raise ValueError("Untrusted event URL")
        response = await client.get(url, follow_redirects=False, timeout=15)
        if not response.is_redirect:
            break
        url = str(response.url.join(response.headers["location"]))
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "lxml")
    description = soup.select_one(".tribe-events-single-event-description")
    if description is None:
        return ""
    return str(description)


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(unescape(html), "lxml")
    for tag in soup.find_all(["p", "div", "br", "li"]):
        tag.insert_before("\n")
        tag.insert_after("\n")
    return "\n".join(line.strip() for line in soup.get_text().splitlines() if line.strip())


def parse_segments(event_date: date, text: str) -> list[ParsedOutageSegment]:
    from app.subscriptions.zones import resolve_locations

    segments, _, preamble = _parse_schedule(event_date, text)
    if _NEGATIVE.search(text):
        return []
    return [resolve_locations(segment, "", preamble) for segment in segments]


def _parse_schedule(event_date: date, text: str) -> tuple[list[ParsedOutageSegment], bool, str]:
    matches = list(TIME_RE.finditer(text))
    if not matches:
        return [], False, ""
    preamble = text[:matches[0].start()]
    complete = not _TIME_HINT.search(preamble)
    starts = []
    headings = []
    for match in matches:
        line_start = text.rfind("\n", 0, match.start()) + 1
        prefix = text[line_start:match.start()].strip()
        heading = prefix.endswith(":") and not _TIME_HINT.search(prefix)
        starts.append(line_start if heading or prefix.casefold() == "а также" else match.start())
        headings.append(prefix if heading else "")

    segments = []
    for index, match in enumerate(matches):
        end = starts[index + 1] if index + 1 < len(starts) else len(text)
        lines = []
        for line in text[match.end():end].strip().splitlines():
            if _TIME_HINT.search(line):
                complete = False
                break
            lines.append(line)
        zone_text = " ".join(" ".join(lines).split()).strip(" -–—:;")
        if headings[index]:
            zone_text = f"{headings[index]} {zone_text}".strip().rstrip(":")
        if not normalize_text(zone_text):
            complete = False
            continue
        starts_at = time(int(match.group("start")), int(match.group("start_min")))
        ends_at = None
        duration_text = None
        if match["duration"]:
            duration_text = "1,5–2 часа"
        else:
            ends_at = time(int(match["end"]), int(match["end_min"]))

            if ends_at <= starts_at:
                tomorrow = event_date + timedelta(days=1)
                marker = re.match(r"\s*(следующего дня|\d{1,2}\.\d{1,2}\.\d{4})\b", text[match.end():], re.I)
                if ends_at == starts_at or not marker or (
                    marker[1][0].isdigit() and datetime.strptime(marker[1], "%d.%m.%Y").date() != tomorrow
                ):
                    complete = False
                    continue
                zone_text = zone_text.removeprefix(marker[1]).lstrip(" -–—:;")
                lines[0] = lines[0].removeprefix(marker[1]).lstrip(" -–—:;")
                if not zone_text:
                    complete = False
                    continue

        # Preserve the source's full area for display. Only affirmative mentions
        # can become subscription terms. Continuations may contain bare street
        # names and house numbers, so accept only labelled settlements there.
        included = _EXCEPTION.split("\n".join(lines), maxsplit=1)[0].splitlines()
        first = included[0].lstrip(" -–—:;") if included else ""
        if headings[index]:
            first = f"{headings[index]} {first}".strip()
        district = _extract_district(first)
        locality = _extract_locality(first)
        streets = _extract_streets(first)
        landmarks = _extract_landmarks(first, locality)
        for line in included[1:]:
            streets.extend(_extract_streets(line))
            landmarks.extend(_explicit_settlements(line, locality))
        normalized_zone = normalize_text(zone_text)
        segments.append(
            ParsedOutageSegment(
                event_date=event_date,
                starts_at=starts_at,
                ends_at=ends_at,
                duration_text=duration_text,
                raw_zone=zone_text,
                normalized_zone=normalized_zone,
                district=comparable_name(district),
                locality=comparable_name(locality),
                streets=streets,
                landmarks=list(dict.fromkeys(landmarks)),
                segment_hash=stable_hash(
                    event_date.isoformat(),
                    starts_at.isoformat(timespec="minutes"),
                    ends_at.isoformat(timespec="minutes") if ends_at else duration_text,
                    normalized_zone,
                ),
            )
        )
    return segments, complete, preamble


def _extract_district(text: str) -> str | None:
    match = DISTRICT_RE.search(text)
    return match.group("district").strip() if match else None


def _extract_locality(text: str) -> str | None:
    match = LOCALITY_RE.search(text)
    if match:
        return _normalize_locality_form(match.group("locality").strip())
    normalized = normalize_text(text)
    if "грозного" in normalized or "грозный" in normalized:
        return "Грозный"
    if "гудермеса" in normalized or "гудермес" in normalized:
        return "Гудермес"
    return None


def _extract_streets(text: str) -> list[str]:
    if not STREET_MARKER_RE.search(text):
        return []
    normalized = re.sub(r"^.*?:", "", text, count=1).replace(";", ",")
    candidates = []
    for piece in split_csv_like(normalized):
        if not STREET_MARKER_RE.search(piece):
            continue
        cleaned = re.sub(r"^.*?(улицы|ул\.|пер-ки|пер\.|пр\.|б-р\.?)\s*", "", piece, count=1, flags=re.I)
        cleaned = re.sub(r"\s+и\s+.*$", "", cleaned, count=1, flags=re.I)
        cleaned = cleaned.strip(" .;:-")
        if not cleaned:
            continue
        lowered = normalize_text(cleaned)
        if any(marker in lowered for marker in ["район", "часть г", "сзо"]):
            continue
        parenthesized = re.findall(r"\(([^)]+)\)", cleaned)
        base_name = re.sub(r"\s*\([^)]*\)", "", cleaned).strip(" .;:-")
        for value in [base_name, *parenthesized]:
            normalized_value = comparable_name(value)
            if normalized_value and normalized_value != "частично":
                candidates.append(normalized_value)
    return candidates


def _explicit_settlements(text: str, primary_locality: str | None) -> list[str]:
    primary = comparable_name(primary_locality)
    landmarks = []
    for match in SETTLEMENT_RE.finditer(text):
        locality = comparable_name(_normalize_locality_form(match[0].strip()))
        if locality and locality != primary:
            landmarks.append(locality)
    return landmarks


def is_valid_landmark(raw_value: str, normalized_value: str | None = None) -> bool:
    """Отсекает технические объекты, номера домов, учреждения и обрывки фраз."""
    normalized = normalized_value if normalized_value is not None else comparable_name(raw_value)
    if not normalized or len(normalized) < 2 or len(normalized) > 50:
        return False
    if len(normalized.split()) > 4 or not _CYRILLIC_RE.search(normalized):
        return False
    raw_clean = raw_value.strip()
    if (
        _LANDMARK_HOUSE_RE.search(normalized)
        or _LANDMARK_TECH_RE.search(normalized)
        or _LANDMARK_SENTENCE_RE.search(normalized)
    ):
        return False
    if not _RESIDENTIAL_PREFIX_RE.match(raw_clean) and _LANDMARK_FACILITY_RE.search(normalized):
        return False
    return True


def _extract_landmarks(text: str, primary_locality: str | None) -> list[str]:
    primary = comparable_name(primary_locality)
    landmarks = _explicit_settlements(text, primary_locality)

    landmark_text = _ADDRESS_LIST.sub("", text)
    for piece in split_csv_like(re.sub(r"^.*?:", "", landmark_text, count=1)):
        if STREET_MARKER_RE.search(piece):
            continue
        cleaned = piece.strip(" .;:-")
        if not cleaned:
            continue
        if "район" in normalize_text(cleaned):
            continue
        base_name = re.sub(r"\s*\([^)]*\)", "", cleaned).strip(" .;:-")
        parenthesized = re.findall(r"\(([^)]+)\)", cleaned)
        for value in [base_name, *parenthesized]:
            value = re.sub(r"^част(?:ь|ично)\s+", "", value.strip(), count=1, flags=re.I)
            normalized_value = comparable_name(_normalize_locality_form(value))
            if (
                normalized_value
                and normalized_value not in {primary, "частично"}
                and is_valid_landmark(value, normalized_value)
            ):
                landmarks.append(normalized_value)

    return list(dict.fromkeys(landmarks))


_STANITSA_PREFIX_RE = re.compile(r"^ст\.\s*(.+)$")

# Explicit, collision-free genitive/prepositional forms -> nominative locality names.
_LOCALITY_CASE_FORMS: dict[str, str] = {
    "грозного": "Грозный",
    "грозном": "Грозный",
    "гудермеса": "Гудермес",
    "гудермесе": "Гудермес",
    "аргуна": "Аргун",
    "аргуне": "Аргун",
    "урус-мартана": "Урус-Мартан",
    "урус-мартане": "Урус-Мартан",
    "ачхой-мартана": "Ачхой-Мартан",
    "ачхой-мартане": "Ачхой-Мартан",
    "курчалоя": "Курчалой",
    "курчалое": "Курчалой",
    "ойсхары": "Ойсхара",
    "ойсхаре": "Ойсхара",
    "серноводского": "Серноводское",
    "серноводском": "Серноводское",
    "серноводска": "Серноводск",
    "серноводске": "Серноводск",
    "шелковской": "Шелковская",
    "наурской": "Наурская",
    "ассиновской": "Ассиновская",
    "червленной": "Червленная",
    "знаменского": "Знаменское",
    "знаменском": "Знаменское",
    "надтеречного": "Надтеречное",
    "надтеречном": "Надтеречное",
    "шатоя": "Шатой",
    "шатое": "Шатой",
    "шароя": "Шарой",
    "шарое": "Шарой",
    "алхан-юрта": "Алхан-Юрт",
    "алхан-чурта": "Алхан-Чурт",
    "алхан-калы": "Алхан-Кала",
    "бачи-юрта": "Бачи-Юрт",
    "катар-юрта": "Катар-Юрт",
    "катыр-юрта": "Катыр-Юрт",
    "мескер-юрта": "Мескер-Юрт",
    "ножай-юрта": "Ножай-Юрт",
    "толстой-юрта": "Толстой-Юрт",
    "цоци-юрта": "Цоци-Юрт",
    "чечен-аула": "Чечен-Аул",
    "валерика": "Валерик",
    "герменчука": "Герменчук",
    "майртупа": "Майртуп",
    "аллероя": "Аллерой",
    "самашек": "Самашки",
    "автуров": "Автуры",
    "гойтей": "Гойты",
    "гойтов": "Гойты",
    "новых атагов": "Новые Атаги",
    "новых-атагов": "Новые-Атаги",
    "старых атагов": "Старые Атаги",
    "старых-атагов": "Старые-Атаги",
}


def _normalize_locality_form(value: str) -> str:
    comparable = comparable_name(value)
    if comparable is None:
        return value
    if nominative := _LOCALITY_CASE_FORMS.get(comparable):
        return nominative
    if match := _STANITSA_PREFIX_RE.match(comparable):
        if nominative := _LOCALITY_CASE_FORMS.get(match.group(1)):
            return f"ст. {nominative}"
    return value


def _parse_event_date(payload: dict[str, Any]) -> date:
    details = payload.get("start_date_details") or {}
    if isinstance(details, dict) and details.get("year") and details.get("month") and details.get("day"):
        try:
            return date(int(details["year"]), int(details["month"]), int(details["day"]))
        except (ValueError, TypeError, OverflowError):
            pass
    start_date = str(payload.get("start_date") or "")
    return datetime.fromisoformat(start_date).date()


def _last_event_date(payload: dict[str, Any], start: date) -> date:
    raw_end = str(payload.get("end_date") or "")
    if raw_end and (stamp := _parse_datetime(raw_end)):
        end = stamp.date()
        at_midnight = len(raw_end) > 10 and stamp.time() == time.min
    elif details := payload.get("end_date_details"):
        end = date(int(details["year"]), int(details["month"]), int(details["day"]))
        at_midnight = "hour" in details and "minutes" in details and all(
            int(details.get(unit, 0)) == 0 for unit in ("hour", "minutes", "seconds")
        )
    elif raw_end:
        raise ValueError("Invalid calendar end")
    else:
        return start
    return end - timedelta(days=1) if end > start and at_midnight else end


def _timestamp(payload: dict, key: str) -> datetime | None:
    utc = _parse_datetime(payload.get(key + "_utc"))
    if utc and len(str(payload.get(key + "_utc"))) > 10:
        return utc if utc.tzinfo else utc.replace(tzinfo=UTC)
    local = _parse_datetime(payload.get(key))
    if local and not local.tzinfo and payload.get("timezone") == "Europe/Moscow":
        return local.replace(tzinfo=ZoneInfo("Europe/Moscow"))
    return local if local and local.tzinfo else None


def _parse_datetime(value: object) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _count(value: object) -> int | None:
    if value is None:
        return None
    if not str(value).isdecimal():
        raise ValueError("Invalid calendar count")
    return int(str(value))
