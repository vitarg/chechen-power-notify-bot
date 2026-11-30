from __future__ import annotations

import re
from datetime import date, timedelta

from pydantic import HttpUrl, ValidationError

from app.domain import ParsedEvent
from app.sources.chechenenergo import TIME_RE

_GROZNY = r"грозн(?:ый|ого|ом|ому|ым)"
_CITY = rf"(?:г\.\s*|г\s+|город(?:а|е|у|ом)?\s+){_GROZNY}"
_DISTRICT = r"(?:район(?:а|е|у|ом)?|р-н(?:а|е|у|ом)?)"
_DISTRICT_IDS = {
    "ахматовск": "akhmatovsky",
    "байсангуровск": "baysangurovsky",
    "висаитовск": "visaitovsky",
    "путинск": "putinsky",
    "шейх-мансуровск": "sheikh-mansurovsky",
}
_DISTRICT_STEM = "(?:" + "|".join(stem.replace("-", "[ -]") for stem in _DISTRICT_IDS) + ")"
_DISTRICT_NAME = re.compile(_DISTRICT_STEM)
_CITY_DISTRICT = rf"{_DISTRICT_STEM}(?:ий|ого|ом|ому|им)"
_GROZNY_SCOPE = re.compile(
    rf"\b{_CITY}\b|\b(?:в|по|часть|части)\s+{_GROZNY}\b|"
    rf"^(?:грозный(?=\s*[:,;.]|\s*$|\s+ул\.)|(?:все\s+)?улицы\s+грозного\s*:)|"
    rf"\b{_CITY_DISTRICT}\s+{_DISTRICT}\b"
)
_GROZNY_MENTION = re.compile(rf"\bгрозный\b|\b{_CITY_DISTRICT}(?=\s*(?:,|и\s|район))")
_CITY_NAME_ONLY = re.compile(rf"(?:{_CITY}|грозный)")
_CITY_HEADER = re.compile(rf"(?:(?:часть|все)\s+)?(?:улицы\s+грозного|{_CITY}|грозный)\s*:\s*(?=\S)", re.I)
_ADDRESS_PREFIX = re.compile(r"^(?:ул\.|улиц|пер\.|переул|пр\.|проспект|пос\.|мкр\.|микрорайон|дом\b)")
_NAMED_DISTRICT = rf"{_DISTRICT_STEM}ий\s+(?:район|р-н)(?:\s+{_CITY})?"
_FULL_DISTRICT = re.compile(
    rf"(?:{_CITY}\s*[:,]\s*)?(?:(?:весь|полностью|целиком)\s+{_NAMED_DISTRICT}|"
    rf"{_NAMED_DISTRICT}\s+\(?(?:полностью|целиком)\)?|"
    rf"(?:вся территория|на всей территории)\s+{_DISTRICT_STEM}ого\s+района(?:\s+{_CITY})?)"
)
_OTHER_TERRITORY = re.compile(
    r"\b[а-яё-]+ск(?:ий|ой|ого|ом|ому|им|ие|их)\s+(?:район|р-н)(?:[аеуы]|ом|ов|ах|ам|ами)?\b|"
    r"\b(?:г\.|г\s+|город(?:а|е|у|ом)?\s+)\s*[а-яё]"
)
_TIME_HINT = re.compile(r"(?<![\w.])\d{1,2}[:.]\d{2}(?![\d.])")
_RESTRICTION = re.compile(r"\b(?:кроме|исключая|за исключением|частично|часть|только)\b")
_DASHES = str.maketrans({dash: "-" for dash in "‐‑‒–—"})


def _fold(text: str) -> str:
    return " ".join(text.casefold().translate(_DASHES).split()).strip(" ;.")


def _source_url(value: str) -> str | None:
    try:
        url = HttpUrl(value)
    except ValidationError:
        return None
    if url.scheme != "https" or url.host not in {"chechenenergo.ru", "www.chechenenergo.ru"}:
        return None
    return str(url) if not url.username and not url.password else None


def _city_excerpt(text: str) -> tuple[str | None, bool]:
    zone = _fold(text)
    city = _GROZNY_SCOPE.search(zone)
    other = _OTHER_TERRITORY.search(_GROZNY_SCOPE.sub("", zone))
    if not city and not _GROZNY_MENTION.search(zone) and not _CITY_HEADER.search(zone):
        return None, bool(other)
    if city and not other:
        heading = re.split(r",\s*|\s+и\s+", zone.partition(":")[0])
        if any(_CITY_NAME_ONLY.fullmatch(name) for name in heading):
            if any(not _GROZNY_SCOPE.search(name) and not _ADDRESS_PREFIX.match(name) for name in heading):
                return None, False
        return (None, False) if _CITY_NAME_ONLY.fullmatch(zone) else (text, True)
    if ";" in text:
        # A shared time can contain separately named areas. Keep their source wording.
        parts = [_city_excerpt(part.strip()) for part in text.split(";") if part.strip()]
        title = "; ".join(title for title, _ in parts if title)
        return title or None, all(complete for _, complete in parts)
    header = _CITY_HEADER.search(text)
    if header and ":" in text[:header.start()]:
        # Both areas have their own heading; the preceding district's streets are unrelated.
        city_text = text[header.start():]
        if not _OTHER_TERRITORY.search(_GROZNY_SCOPE.sub("", _fold(city_text))):
            return city_text, True
    return None, False


def build_map_snapshot(events: list[ParsedEvent], start: date, end: date) -> dict:
    days: dict[str, list[dict]] = {}
    incomplete_days: set[str] = set()
    for event in events:
        rows, complete = _grozny_rows(event)
        if event.last_event_date and event.last_event_date != event.event_date:
            # A range on a calendar entry does not assign individual intervals to dates.
            if rows or not complete:
                first = max(start, event.event_date)
                last = min(end, max(event.event_date, event.last_event_date))
                for offset in range((last - first).days + 1):
                    incomplete_days.add((first + timedelta(days=offset)).isoformat())
            continue
        day = event.event_date.isoformat()
        if rows:
            days.setdefault(day, []).extend(rows)
        if not complete:
            incomplete_days.add(day)
    for rows in days.values():
        rows.sort(key=lambda row: (row["startsAt"], row["endsAt"], row["title"], row["id"]))
    return {
        "from": start.isoformat(),
        "through": end.isoformat(),
        "days": days,
        "incompleteDays": sorted(incomplete_days),
    }


def _grozny_rows(event: ParsedEvent) -> tuple[list[dict], bool]:
    # A missing description or an unsupported time range cannot establish an empty day.
    times = list(TIME_RE.finditer(event.raw_text))
    if not times or len(times) != len(event.segments):
        return [], False
    introduction = _fold(event.raw_text[:times[0].start()])
    complete = not _TIME_HINT.search(introduction)
    rows = []
    for index, segment in enumerate(event.segments):
        end = times[index + 1].start() if index + 1 < len(times) else len(event.raw_text)
        # Keep the next lines as well: an exception or list of streets can follow a district heading.
        fragment = " ".join(event.raw_text[times[index].end():end].split()).strip(" -–—:;")
        zone = _fold(segment.raw_zone)
        if not zone or _TIME_HINT.search(fragment):
            complete = False
            continue
        title, classified = _city_excerpt(segment.raw_zone)
        if not classified:
            complete = False
        if title is None:
            if fragment != segment.raw_zone and _GROZNY_SCOPE.search(_fold(fragment)):
                complete = False
            continue
        original = " ".join(segment.raw_zone.split())
        if title == segment.raw_zone:
            title = fragment
        elif fragment.startswith(original):
            title += fragment[len(original):]
        folded_title = _fold(title)
        zone_id = None
        if classified and not _RESTRICTION.search(introduction) and _FULL_DISTRICT.fullmatch(folded_title):
            district = _DISTRICT_NAME.search(folded_title)
            zone_id = _DISTRICT_IDS[district.group().replace(" ", "-")]
        rows.append(
            {
                "id": f"{event.external_id}-{segment.segment_hash}",
                "title": title,
                "zoneId": zone_id,
                "startsAt": segment.starts_at.isoformat(timespec="minutes"),
                "endsAt": segment.ends_at.isoformat(timespec="minutes"),
                "sourceUrl": _source_url(event.url),
            }
        )
    if not rows and (_GROZNY_SCOPE.search(introduction) or _GROZNY_SCOPE.search(_fold(event.title))):
        complete = False
    return rows, complete
