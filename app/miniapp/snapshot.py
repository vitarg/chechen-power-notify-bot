from __future__ import annotations

import re
from datetime import date, timedelta

from pydantic import HttpUrl, ValidationError

from app.domain import ParsedEvent
from app.sources.chechenenergo import TIME_RE
from app.subscriptions.catalog import segment_zone_options

_GROZNY = r"грозн(?:ый|ого|ом|ому|ым)"
_CITY = rf"(?:г\.\s*|г\s+|город(?:а|е|у|ом)?\s+){_GROZNY}"
_DISTRICT_IDS = {
    "ахматовск": "akhmatovsky",
    "байсангуровск": "baysangurovsky",
    "висаитовск": "visaitovsky",
    "путинск": "putinsky",
    "шейх-мансуровск": "sheikh-mansurovsky",
}
_DISTRICT_STEM = "(?:" + "|".join(stem.replace("-", "[ -]") for stem in _DISTRICT_IDS) + ")"
_DISTRICT_NAME = re.compile(_DISTRICT_STEM)
_NAMED_DISTRICT = rf"{_DISTRICT_STEM}ий\s+(?:район|р-н)(?:\s+{_CITY})?"
_FULL_DISTRICT = re.compile(
    rf"(?:{_CITY}\s*[:,]\s*)?(?:(?:весь|полностью|целиком)\s+{_NAMED_DISTRICT}|"
    rf"{_NAMED_DISTRICT}\s+\(?(?:полностью|целиком)\)?|"
    rf"(?:вся территория|на всей территории)\s+{_DISTRICT_STEM}ого\s+района(?:\s+{_CITY})?)"
)
_TIME_HINT = re.compile(r"(?<![\w.])\d{1,2}[:.]\d{2}(?![\d.])")
_RESTRICTION = re.compile(r"\b(?:кроме|исключая|за исключением|частично|часть|только)\b")
_DASHES = str.maketrans({dash: "-" for dash in "‐‑‒–—"})

# Canonical names of the 15 municipal districts in the regional OSM layer.
_MUNICIPALITIES = (
    "ачхой-мартановский", "веденский", "грозненский", "гудермесский", "итум-калинский",
    "курчалоевский", "надтеречный", "наурский", "ножай-юртовский", "серноводский",
    "урус-мартановский", "шалинский", "шаройский", "шатойский", "шелковской",
)
_MUNICIPAL_IDS = {name[:-2]: name for name in _MUNICIPALITIES}
_MUNICIPAL_STEMS = "|".join(stem.replace("-", "[ -]") for stem in _MUNICIPAL_IDS)
_ADJECTIVE_END = r"(?:ий|ый|ой|ого|ому|ом|ым|им|ых|их|ые|ие)"
_GROUP_NAME = rf"(?:{_MUNICIPAL_STEMS}|{_DISTRICT_STEM}){_ADJECTIVE_END}"
_AREA_NAME = re.compile(rf"\b(?P<stem>{_MUNICIPAL_STEMS}|{_DISTRICT_STEM}){_ADJECTIVE_END}\b")
_AREA_IDS = {**_MUNICIPAL_IDS, **_DISTRICT_IDS}
_LIST_SEPARATOR = r"(?:\s*,\s*(?:и\s+)?|\s+и\s+)"
_DISTRICT_GROUP = re.compile(
    rf"\b{_GROUP_NAME}(?:{_LIST_SEPARATOR}(?:(?:частично|часть)\s+)?{_GROUP_NAME})*"
    r"\s+(?:муниципальн[а-я]+\s+)?(?:район|р-н)(?:а|е|у|ом|ы|ов|ах|ам|ами)?\b"
)
_NEXT_HEADING = re.compile(
    rf"(\b(?:район|р-н)(?:а|е|у|ом|ы|ов|ах|ам|ами)?(?:\s+{_CITY})?){_LIST_SEPARATOR}"
    rf"(?=(?:(?:весь|частично|часть|полностью|целиком)\s+)?{_DISTRICT_GROUP.pattern})"
)
_EXCEPT = re.compile(r"\b(?:кроме|исключая|за исключением)\b")
_WHOLE_GROUP = re.compile(
    r"(?:(?:весь|все|оба|полностью|целиком|вся территория|на всей территории|по всему|во всем) #|"
    r"#\s*\(?(?:полностью|целиком)\)?)"
)
_PART = re.compile(
    r"\b(?:часть|частично|частичн(?:ое|ые) отключени[ея](?: света| электроэнергии)?(?: в)?)\s*[:–-]?\s*$"
)
_SCOPE_TAIL = re.compile(rf"^(?:\s*,?\s*{_CITY}\b)?(?:\s+\(?(?:полностью|целиком)\)?)?")
_ADDRESS = re.compile(r"^(?:ул\.|пер\.|пр\.|мкр\.|(?:улиц[аые]|переулок|проспект|микрорайон)\b)\s*\w")
_LOCAL_DETAIL = re.compile(
    r"\s*[:,( -]*\s*(?:частично\b|часть\b|кроме\b|исключая\b|за исключением\b|только\b|"
    r"(?:с|ст|ст-ца|пос|г|п|х|ул|пер|пр|мкр)\.\s*\w|"
    r"(?:село|села|станицы?|станица|поселок|поселки|хутор|улиц[аые]|переулок|проспект|микрорайон)\s+\w)"
)


def _fold(text: str) -> str:
    folded = " ".join(text.casefold().replace("ё", "е").translate(_DASHES).split())
    return re.sub(r" ?- ?", "-", folded).strip(" ;.")


def _source_url(value: str) -> str | None:
    try:
        url = HttpUrl(value)
    except ValidationError:
        return None
    if url.scheme != "https" or url.host not in {"chechenenergo.ru", "www.chechenenergo.ru"}:
        return None
    return str(url) if not url.username and not url.password else None


def _district_clauses(title: str):
    for part in _fold(title).split(";"):
        exception = _EXCEPT.search(part)
        stop = exception.start() if exception else len(part)
        yield from (_NEXT_HEADING.sub(r"\1;", part[:stop]) + part[stop:]).split(";")


def district_coverage(title: str, *, preamble: str | None = "") -> dict[str, list[str]]:
    mentioned = []
    whole = []
    partial = []
    detached_text = False
    previous_names = []
    restricted = bool(preamble and (_RESTRICTION.search(preamble) or _PART.search(preamble)))
    for part in _district_clauses(title):
        clause = part.strip(" .")
        if not clause:
            continue
        included = _EXCEPT.split(clause, maxsplit=1)[0]
        names = []
        for group in _DISTRICT_GROUP.finditer(included):
            members = list(_AREA_NAME.finditer(group[0]))
            for member in members:
                district_id = _AREA_IDS[member["stem"].replace(" ", "-")]
                names.append(district_id)
                prefix = clause[:group.start() + member.start()]
                suffix = _SCOPE_TAIL.sub("", clause[group.end():], count=1)
                if _PART.search(prefix) or (len(members) == 1 and _LOCAL_DETAIL.match(suffix)):
                    partial.append(district_id)
        mentioned.extend(names)
        if not names:
            # A following list of streets or an exception can qualify an earlier district heading.
            detached_text = True
            if len(previous_names) == 1 and (_EXCEPT.match(clause) or _ADDRESS.match(clause)):
                partial.extend(previous_names)
        elif restricted and len(names) == 1 and _DISTRICT_GROUP.fullmatch(clause):
            partial.extend(names)
        elif not _RESTRICTION.search(clause) and (
            _WHOLE_GROUP.fullmatch(_DISTRICT_GROUP.sub("#", clause)) or _FULL_DISTRICT.fullmatch(clause)
        ):
            if restricted:
                partial.extend(names)
            elif preamble is not None:
                whole.extend(names)
        previous_names = names
    confirmed = [] if detached_text else list(dict.fromkeys(whole))
    return {
        "districtIds": list(dict.fromkeys(mentioned)),
        "fullDistrictIds": confirmed,
        "partialDistrictIds": [district_id for district_id in dict.fromkeys(partial) if district_id not in confirmed],
    }


def snapshot_districts(row: dict) -> dict:
    if "partialDistrictIds" in row:
        return row
    # Old snapshots omit the preamble. Keep only coverage already confirmed at sync.
    recovered = district_coverage(row["title"], preamble=None)
    full = list(row.get("fullDistrictIds", []))
    if row.get("zoneId") and row["zoneId"] not in full:
        full.append(row["zoneId"])
    return {
        **row, **recovered,
        "districtIds": list(dict.fromkeys([*row.get("districtIds", []), *recovered["districtIds"], *full])),
        "fullDistrictIds": full,
        "partialDistrictIds": [item for item in recovered["partialDistrictIds"] if item not in full],
    }


def build_map_snapshot(events: list[ParsedEvent], start: date, end: date) -> dict:
    days: dict[str, list[dict]] = {}
    incomplete_days: set[str] = set()
    for event in events:
        rows, complete = _event_rows(event)
        if event.last_event_date and event.last_event_date != event.event_date:
            # A range on a calendar entry does not assign individual intervals to dates.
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
        "scope": "all-territories",
        "from": start.isoformat(),
        "through": end.isoformat(),
        "days": days,
        "incompleteDays": sorted(incomplete_days),
    }


def _event_rows(event: ParsedEvent) -> tuple[list[dict], bool]:
    # A missing description or an unsupported time range cannot establish an empty day.
    times = list(TIME_RE.finditer(event.raw_text))
    if not times or len(times) != len(event.segments):
        return [], False
    introduction = _fold(event.raw_text[:times[0].start()])
    complete = not _TIME_HINT.search(introduction)
    starts = []
    headings = []
    for interval in times:
        line_start = event.raw_text.rfind("\n", 0, interval.start()) + 1
        prefix = event.raw_text[line_start:interval.start()].strip()
        # Some notices put a territory heading before the time on the same line.
        if prefix.endswith(":") and not _TIME_HINT.search(prefix):
            starts.append(line_start)
            headings.append(prefix)
        else:
            starts.append(interval.start())
            headings.append("")
    rows = []
    for index, segment in enumerate(event.segments):
        end = starts[index + 1] if index + 1 < len(times) else len(event.raw_text)
        # Keep the next lines as well: an exception or list of streets can follow a district heading.
        fragment = event.raw_text[times[index].end():end]
        title = " ".join(fragment.split()).strip(" -–—:;")
        if _TIME_HINT.search(title):
            # Preserve a clear interval before a separate, unsupported time on the next line.
            complete = False
            lines = fragment.strip().splitlines()
            index_of_extra_time = next(i for i, line in enumerate(lines) if _TIME_HINT.search(line))
            title = " ".join(" ".join(lines[:index_of_extra_time]).split()).strip(" -–—:;")
        if headings[index]:
            title = f"{headings[index]} {title}".strip().rstrip(":")
        if not _fold(title):
            complete = False
            continue
        folded_title = _fold(title)
        zone_id = None
        coverage = district_coverage(title, preamble=introduction)
        if coverage["fullDistrictIds"] and _FULL_DISTRICT.fullmatch(folded_title):
            district = _DISTRICT_NAME.search(folded_title)
            zone_id = _DISTRICT_IDS[district.group().replace(" ", "-")]
        rows.append(
            {
                "id": f"{event.external_id}-{segment.segment_hash}",
                "title": title,
                "zoneId": zone_id,
                "subscriptionZones": segment_zone_options(segment),
                **coverage,
                "startsAt": segment.starts_at.isoformat(timespec="minutes"),
                "endsAt": segment.ends_at.isoformat(timespec="minutes"),
                "sourceUrl": _source_url(event.url),
            }
        )
    return rows, complete
