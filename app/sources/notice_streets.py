"""Street mentions in Grozny outage notices, with the district and limits stated by the publisher."""

import re

CITY_DISTRICT_IDS = {
    "ахматовск": "akhmatovsky",
    "байсангуровск": "baysangurovsky",
    "висаитовск": "visaitovsky",
    "путинск": "putinsky",
    "шейх-мансуровск": "sheikh-mansurovsky",
}
_DISTRICT = "|".join(CITY_DISTRICT_IDS).replace("-", "[ -]")
_GROZNY = r"Грозн(?:ый|ого|ом|ому)"
_CITY_PREFIX = r"(?:г\.\s*|город(?:а|е)?\s+)"
_AREA = re.compile(
    rf"\b(?P<district>{_DISTRICT})(?:ий|ого|ом)\s+(?:район(?:а|е)?|р-н)"
    rf"(?:\s+{_CITY_PREFIX}{_GROZNY})?\b"
    rf"|\b(?P<grozny>{_CITY_PREFIX}{_GROZNY}\b|{_GROZNY}(?=\s*:))"
    r"|\b(?:г\.\s*|город(?:а|е)?\s+|с\.\s*|село\s+|ст\.\s*|станица\s+|х\.\s*)[А-ЯЁ][а-яё-]+"
    r"|\b[а-яё-]+(?:ский|ского|ском|ские|ских)\s+район(?:а|е|ы|ов)?\b",
    re.I,
)
_TYPES = {
    "street": r"ул\.|улиц[аыуе]\b",
    "lane": r"пер\.|переул(?:ок|ки|ка)\b",
    "avenue": r"пр-т\.?|проспект(?:ы|а)?\b",
    "highway": r"ш\.|шоссе\b",
    "boulevard": r"б-р\.?|бульвар(?:ы|а)?\b",
    "passage": r"проезд(?:ы|а)?\b",
}
_TYPED = re.compile("|".join(f"(?P<{k}>{v})" for k, v in _TYPES.items()), re.I)
_AND_TYPED = re.compile(r"\s+и\s+(?=(?:" + "|".join(_TYPES.values()) + "))", re.I)
_LIST = re.compile(r"^(улицы|переулки|проспекты|бульвары|проезды)\b\s*:?\s*", re.I)
_POSTFIX = re.compile(r"\s+(улица|переулок|проспект|шоссе|бульвар|проезд)$", re.I)
_EXCEPT = re.compile(r"\b(?:кроме|исключая|за исключением)\b", re.I)
_HOUSE = re.compile(r"^(?:д\.|дом(?:а|ов)?\b|№|\d+[а-я]?(?:[-/]\d+[а-я]?)?$)", re.I)
_HOUSE_SUFFIX = re.compile(r"\s+\d+[а-я]?(?:[-–/]\d+[а-я]?)?$", re.I)
_LIMIT = re.compile(
    r"(?:^|[\s(:])(?:(?:между|от|до|частично|часть|участок|только|дом(?:а|ов)?|"
    r"(?:не)?ч[её]тн\w*|сторон[ауы]|частный сектор)\b|д\.\s*\d|№\s*\d)",
    re.I,
)
_PARENTHESES = re.compile(r"\s*\(([^()]*)\)\s*$")
_ALIAS = re.compile(r"[А-ЯЁ][а-яёА-ЯЁ .-]*")
_NON_STREET = re.compile(
    r"\b(?:участ(?:ок|ки)|район|городок|школа|поселок|село|МКД|СНТ|СОШ|ТП|подстанция|больница)\b"
    r"|^(?:пос|п|с|гор|г|ст|мкр)\.", re.I,
)
_NAME = re.compile(r"(?=.*[А-Яа-яЁё])[\w .Ёё'-]+", re.U)
_NUMBERED_LANES = re.compile(
    r"(?<![\w-])(?P<numbers>\d+(?:(?:\s*,\s*|\s+и\s+)\d+)+)\s*пер\.\s*(?P<name>[^,;:\n]+)", re.I,
)


def _expand_lanes(match: re.Match) -> str:
    return ", ".join(f"пер. {number}-й {match['name']}" for number in re.findall(r"\d+", match["numbers"]))


def _area_sections(text: str):
    active = False
    district_id = None
    start = 0
    for match in _AREA.finditer(text):
        if active:
            yield district_id, text[start:match.start()]
        stem = match["district"]
        clause_start = max(text.rfind(";", 0, match.start()), text.rfind("\n", 0, match.start())) + 1
        excluded = _EXCEPT.search(text, clause_start, match.start())
        active = bool(stem or match["grozny"]) and not excluded
        district_id = CITY_DISTRICT_IDS[stem.casefold().replace(" ", "-")] if stem else None
        start = match.end()
    if active:
        yield district_id, text[start:]


def _restrict(street: dict | None, detail: str) -> None:
    if street:
        street["restricted"] = True
        if detail:
            street["detail"] = ", ".join(filter(None, (street.get("detail"), detail)))


def _section_streets(text: str, district_id: str | None):
    rows = []
    # Number lists immediately before "пер." enumerate lanes, not houses.
    text = _NUMBERED_LANES.sub(_expand_lanes, text)
    houses = False
    last = None
    for clause in re.split(r"[;\n]", text):
        list_kind = None
        list_limit = ""
        exception = _EXCEPT.search(clause)
        included = clause[:exception.start()] if exception else clause
        items = []
        for item in included.strip(" :,-–—").split(","):
            # "между ул. А и ул. Б" names endpoints of the previous street.
            items.extend([item] if _LIMIT.search(item) else _AND_TYPED.split(item))
        for raw in items:
            item = raw.strip(" :")
            if not item:
                continue
            if _HOUSE.match(item):
                _restrict(last, item)
                continue
            if re.match(r"^(?:между|от|до)\s", item, re.I):
                _restrict(last, item)
                continue
            building_heading = re.match(r"^МКД\b\s*:?\s*", item, re.I)
            if building_heading:
                houses = True
                list_kind = None
                item = item[building_heading.end():]
            partial = re.match(r"^(?:часть|частично|участок)\s+", item, re.I)
            partial_text = partial[0].strip() if partial else ""
            if partial:
                item = item[partial.end():]
            marker = _TYPED.match(item)
            plural = _LIST.match(item)
            if plural:
                list_kind = marker.lastgroup
                list_limit = partial_text
                if not building_heading:
                    houses = False
            kind = marker.lastgroup if marker else list_kind
            name = item[marker.end():].lstrip(" :") if marker else item
            limit = _LIMIT.search(name) or _HOUSE_SUFFIX.search(name)
            detail = name[limit.start():].strip(" ()") if limit else ""
            if limit:
                name = name[:limit.start()]
            name = name.rstrip(" :")
            # "(Шахтеров)" is an alias; "(1–10)" qualifies the affected addresses.
            qualifier = _PARENTHESES.search(name)
            if qualifier:
                if not detail and not _ALIAS.fullmatch(qualifier[1]):
                    detail = qualifier[1]
                name = name[:qualifier.start()].strip()
            suffix = _POSTFIX.search(name)
            if suffix:
                kind = _TYPED.fullmatch(suffix[1]).lastgroup
                name = name[:suffix.start()]
            if not kind or not _NAME.fullmatch(name) or _NON_STREET.search(name):
                last = None
                continue
            detail = detail or partial_text or list_limit or ("МКД" if houses else "")
            last = {"name": name, "kind": kind, "districtId": district_id, "restricted": bool(detail)}
            if detail:
                last["detail"] = detail
            rows.append(last)
        if exception:
            _restrict(last, clause[exception.start():].strip())
    return rows


def parse_notice_streets(text: str) -> list[dict]:
    """Keep distinct streets within each explicit city/district section in source order."""
    streets = {}
    for district_id, section in _area_sections(re.sub(r"[^\S\n]+", " ", text)):
        for street in _section_streets(section, district_id):
            key = (district_id, street["kind"], street["name"].casefold().replace("ё", "е"))
            if key not in streets:
                streets[key] = street
            elif street["restricted"]:
                _restrict(streets[key], street.get("detail", ""))
    return list(streets.values())
