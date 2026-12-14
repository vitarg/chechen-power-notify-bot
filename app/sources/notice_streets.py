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
_STREET_HEADING = re.compile(r"\b(?:часть\s+улиц(?:\s+и\s+переулков)?|улицы)\s+$", re.I)
# Keep initials case-sensitive inside _AREA so that "с. Самашки" still ends the city section.
_INITIALS = re.compile(r"(?-i:(?:[А-ЯЁ]\. *)+)")
_AREA = re.compile(
    # A singular road marker disambiguates "ул.Х.Кааева"; "переулки с. ..." still names a village.
    rf"(?P<initials>(?<![а-яё])(?:ул\.|пер\.|пр\.|улиц[аеу]\b|переул(?:ок|ка)\b) *{_INITIALS.pattern})"
    rf"|\b(?P<district>{_DISTRICT})(?:ий|ого|ом)\s+(?:район(?:а|е)?|р-н)"
    rf"(?:\s+{_CITY_PREFIX}{_GROZNY})?\b"
    rf"|\b(?P<grozny>{_CITY_PREFIX}{_GROZNY}\b|{_GROZNY}(?=\s*:))"
    r"|\b(?:г\.\s*|город(?:а|е)?\s+|с\.\s*|село\s+|ст\.\s*|станица\s+|х\.\s*|хутор\s+)[А-ЯЁ][а-яё-]+"
    r"|\b[а-яё-]+(?:ский|ского|ском|ские|ских)\s+район(?:а|е|ы|ов)?\b",
    re.I,
)
_TYPES = {
    "street": r"ул\.|улиц[аыуе]\b",
    "lane": r"пер\.|пер-ки\b|переул(?:ок|ки|ка)\b",
    "avenue": r"пр\.|пр-т\.?|проспект(?:ы|а)?\b",
    "highway": r"ш\.|шоссе\b",
    "boulevard": r"б-р\.?|бульвар(?:ы|а)?\b",
    "passage": r"проезд(?:ы|а)?\b",
}
_TYPED = re.compile("|".join(f"(?P<{k}>{v})" for k, v in _TYPES.items()), re.I)
_AND_TYPED = re.compile(r"\s+и\s+(?=(?:" + "|".join(_TYPES.values()) + "))", re.I)
_LIST = re.compile(r"\b(улицы|переулки|проспекты|бульвары|проезды)\b\s*:?\s*", re.I)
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
_ALIAS_PREFIX = re.compile(r"^(?:бывш(?:ая|ий|ее)?\.?|ранее|стар(?:ая|ый|ое)?\.?)\s+", re.I)
_ORDINAL_PREFIX = re.compile(r"^(?P<ord>\d+-[йяе])\s+", re.I)
_ALIAS_START = re.compile(r"^(?:[А-ЯЁ]|\d+(?:-[йяе])?\s+[А-ЯЁ])")
_NON_STREET = re.compile(
    r"\b(?:участ(?:ок|ки)|район|городок|школа|поселок|село|МКД|СНТ|СОШ|ТП|подстанция|больница)\b"
    r"|^(?:пос|п|с|гор|г|ст|мкр)\.", re.I,
)
_NAME = re.compile(r"(?=.*[А-Яа-яЁё])[\w .Ёё'-]+", re.U)
_NUMBERED_LINE = re.compile(r"\d+(?:-я)? линия", re.I)
_PARTIAL = re.compile(r"(?:часть|частично|участок|середина) ", re.I)
_NUMBERED_LANES = re.compile(
    rf"(?:^|(?<=[,;:\n]))(?P<space> *)(?P<partial>{_PARTIAL.pattern})?"
    r"(?P<numbers>\d+-й|\d+(?:(?: *, *| и )\d+)*) *пер\. *(?P<name>[^,;:\n]+)", re.I,
)


def _expand_lanes(match: re.Match) -> str:
    numbers = match["numbers"]
    prefix = match["space"]
    if "," in numbers:
        previous = re.split(r"[,;\n]", match.string[:match.start()].rstrip(" ,"))[-1].strip()
        if _HOUSE.match(previous) or _HOUSE_SUFFIX.search(previous):
            # "д. 5, 7, 3 пер." still qualifies the preceding street with both houses.
            houses, _, numbers = numbers.rpartition(",")
            prefix += houses + ", "
    partial = match["partial"] or ""
    return prefix + ", ".join(f"{partial}пер. {n}-й {match['name']}" for n in re.findall(r"\d+", numbers))


def expand_numbered_lanes(text: str) -> str:
    """Expand numbered lanes at address boundaries, leaving endpoints inside "между ..." alone."""
    return _NUMBERED_LANES.sub(_expand_lanes, text)


def _area_sections(text: str):
    active = False
    district_id = None
    start = 0
    prefix = ""
    for match in _AREA.finditer(text):
        if match["initials"]:
            continue
        clause_start = max(text.rfind(";", 0, match.start()), text.rfind("\n", 0, match.start())) + 1
        # A list heading also supplies the road marker in "улицы: П.Мусорова, С.Лазо".
        if active and not match["grozny"] and _INITIALS.match(match[0]):
            if (prefix and start >= clause_start) or _LIST.search(text, max(start, clause_start), match.start()):
                continue
        if active:
            yield district_id, prefix + text[start:match.start()]
        stem = match["district"]
        excluded = _EXCEPT.search(text, clause_start, match.start())
        active = bool(stem or match["grozny"]) and not excluded
        district_id = CITY_DISTRICT_IDS[stem.casefold().replace(" ", "-")] if stem else None
        start = match.end()
        prefix = ""
        if (
            match["grozny"]
            and text[start:].lstrip().startswith(":")
            and _STREET_HEADING.search(text, clause_start, match.start())
        ):
            prefix = "улицы"
    if active:
        yield district_id, prefix + text[start:]


def _restrict(street: dict | None, detail: str) -> None:
    if street:
        street["restricted"] = True
        if detail:
            street["detail"] = ", ".join(filter(None, (street.get("detail"), detail)))


def _extract_parenthetical_alias(raw_qualifier: str, primary_name: str) -> str | None:
    raw = raw_qualifier.strip(" :;.,")
    if not raw or _LIMIT.search(raw) or _HOUSE.match(raw) or _NON_STREET.search(raw):
        return None
    candidate = _ALIAS_PREFIX.sub("", raw).strip()
    if marker := _TYPED.match(candidate):
        candidate = candidate[marker.end():].lstrip(" :")
    if suffix := _POSTFIX.search(candidate):
        candidate = candidate[:suffix.start()].strip()
    if (
        not candidate
        or _NON_STREET.search(candidate)
        or not _ALIAS_START.match(candidate)
        or not _NAME.fullmatch(candidate)
    ):
        return None
    if not candidate[0].isdigit():
        if ord_match := _ORDINAL_PREFIX.match(primary_name):
            candidate = f"{ord_match.group('ord')} {candidate}"
    if candidate.casefold().replace("ё", "е") == primary_name.casefold().replace("ё", "е"):
        return None
    return candidate


def _section_streets(text: str, district_id: str | None, *, include_aliases: bool = False):
    rows = []
    houses = False
    house_list = False
    last = None
    for clause in re.split(r"[;\n]", text):
        list_kind = "street" if house_list else None
        list_limit = ""
        exception = _EXCEPT.search(clause)
        included = clause[:exception.start()] if exception else clause
        items = []
        included = expand_numbered_lanes(included.strip(" :,-–—"))
        for item in included.split(","):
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
            building_heading = re.match(r"^МКД\b(?:\s+(по улицам))?\s*:?\s*", item, re.I)
            if building_heading:
                houses = True
                house_list = bool(building_heading[1])
                if house_list:
                    list_kind = "street"
                item = item[building_heading.end():]
            partial = _PARTIAL.match(item)
            partial_text = partial[0].strip() if partial else ""
            if partial:
                item = item[partial.end():]
            marker = _TYPED.match(item)
            plural = _LIST.match(item)
            # "часть улицы X" is singular. Inline "переулки X" do not change the whole list.
            if plural and ":" not in plural[0] and (
                (list_kind == "street" and marker["lane"]) or (marker["street"] and partial_text.casefold() == "часть")
            ):
                plural = None
            if plural:
                list_kind = marker.lastgroup
                list_limit = partial_text
                item = item[plural.end():]
                marker = _TYPED.match(item)
                if not building_heading:
                    houses = False
                    house_list = False
            kind = marker.lastgroup if marker else list_kind
            name = item[marker.end():].lstrip(" :") if marker else item
            limit = _LIMIT.search(name) or _HOUSE_SUFFIX.search(name)
            detail = name[limit.start():].strip(" ()") if limit else ""
            if limit:
                before = name[:limit.start()]
                if before.count("(") > before.count(")"):
                    open_paren = before.rfind("(")
                    detail = name[open_paren:].strip(" ()")
                    name = name[:open_paren]
                else:
                    name = before
            name = name.rstrip(" :")
            # "(Шахтеров)" is an alias; "(1–10)" qualifies the affected addresses.
            alias = None
            qualifier = _PARENTHESES.search(name)
            if qualifier:
                base_name = name[:qualifier.start()].strip()
                alias = _extract_parenthetical_alias(qualifier[1], base_name)
                if not detail and not alias:
                    detail = qualifier[1]
                name = base_name
            suffix = _POSTFIX.search(name)
            if suffix:
                kind = _TYPED.fullmatch(suffix[1]).lastgroup
                name = name[:suffix.start()]
            if not kind and _NUMBERED_LINE.fullmatch(name):
                kind = "street"
            initials = _INITIALS.match(name)
            surname = name[initials.end():] if initials else name
            if not kind or not _NAME.fullmatch(surname) or _NON_STREET.search(surname):
                last = None
                continue
            detail = detail or partial_text or list_limit or ("МКД" if houses else "")
            last = {"name": name, "kind": kind, "districtId": district_id, "restricted": bool(detail)}
            if detail:
                last["detail"] = detail
            if include_aliases and alias:
                last["aliases"] = [alias]
            rows.append(last)
        if exception:
            _restrict(last, clause[exception.start():].strip())
    return rows


def parse_notice_streets(text: str, *, include_aliases: bool = False) -> list[dict]:
    """Keep distinct streets within each explicit city/district section in source order."""
    streets = {}
    for district_id, section in _area_sections(re.sub(r"[^\S\n]+", " ", text)):
        for street in _section_streets(section, district_id, include_aliases=include_aliases):
            key = (district_id, street["kind"], street["name"].casefold().replace("ё", "е"))
            if key not in streets:
                streets[key] = street
            else:
                if street["restricted"]:
                    _restrict(streets[key], street.get("detail", ""))
                if include_aliases and street.get("aliases"):
                    existing = streets[key].setdefault("aliases", [])
                    for alias in street["aliases"]:
                        if alias not in existing:
                            existing.append(alias)
    return list(streets.values())
