from __future__ import annotations

import re
from dataclasses import dataclass

from app.sources.chechenenergo import _LOCALITY_CASE_FORMS
from app.sources.district_coverage import district_coverage
from app.sources.notice_streets import _extract_parenthetical_alias, parse_notice_streets
from app.subscriptions.catalog import ZoneCatalog, ZoneCatalogEntry
from app.subscriptions.places import match_notice_places
from app.subscriptions.reference import (
    SettlementRecord,
    StreetRecord,
    district_stem,
    district_term,
    place_fold,
    reference_registry,
    street_name_key,
    street_term,
)
from app.subscriptions.zones import normalize_zone_term

_FRAGMENT_SPLIT_RE = re.compile(r"[,;\n:]+")
_LOCALITY_PREFIX_RE = re.compile(
    r"^(?:(?:г|с|ст|ст-ца|п|пос|пгт|х|аул|н\.?\s*п)\.\s*"
    r"|(?:город(?:а|е)?|село|села|селение|станица|поселок|аул|хутор)\s+)",
    re.IGNORECASE,
)
_HOUSE_TAIL_RE = re.compile(
    r"(?:\s+(?:д\.?|дом|дома|кв\.?|корп\.?|стр\.?)\s*\d.*|\s+\d+[а-яё]?(?:[-/]\d+[а-яё]?)?)$",
    re.IGNORECASE,
)
_HOUSE_ONLY_RE = re.compile(
    r"^(?:(?:д\.?|дом|кв\.?|корп\.?|стр\.?|подъезд|эт\.?)\s*\d.*|\d+[а-яё]?(?:[-/]\d+[а-яё]?)?)$",
    re.IGNORECASE,
)
_PARENTHESES_RE = re.compile(r"\s*\(([^()]*)\)\s*$")
_STREET_TYPE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("street", r"ул\.|улиц[аыуе]\b"),
    ("lane", r"пер\.|переул(?:ок|ка|ке)\b"),
    ("avenue", r"пр-т\.?|пр\.|проспект(?:а|е)?\b"),
    ("highway", r"ш\.|шоссе\b"),
    ("boulevard", r"б-р\.?|бульвар(?:а|е)?\b"),
    ("passage", r"проезд(?:а|е)?\b"),
)
_STREET_PREFIX_RE = re.compile(
    r"^(?:" + "|".join(f"(?P<{kind}>{pattern})" for kind, pattern in _STREET_TYPE_PATTERNS) + r")\s*",
    re.IGNORECASE,
)
_STREET_POSTFIX_RE = re.compile(
    r"\s+(?:" + "|".join(f"(?P<{kind}>{pattern})" for kind, pattern in _STREET_TYPE_PATTERNS) + r")$",
    re.IGNORECASE,
)
_STREET_INLINE_RE = re.compile(
    r"(?:^|\s)(?:" + "|".join(f"(?P<{kind}>{pattern})" for kind, pattern in _STREET_TYPE_PATTERNS) + r")\s*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AddressZoneSuggestions:
    raw_text: str
    entries: tuple[ZoneCatalogEntry, ...]


def suggest_zones_for_address(
    raw_text: str,
    catalog: ZoneCatalog,
    *,
    max_entries: int = 10,
) -> AddressZoneSuggestions:
    """Строго и детерминированно подбирает подтверждённые зоны из каталога по тексту адреса.

    Не использует нечёткий поиск (fuzzy) и не подписывает автоматически — возвращает
    кандидатов для явного подтверждения пользователем.
    """
    cleaned_input = " ".join(raw_text.split()).strip()
    if not cleaned_input:
        return AddressZoneSuggestions(raw_text="", entries=())

    registry = reference_registry()
    by_norm = {entry.normalized_name: entry for entry in catalog.entries}

    # 1. Districts (city + municipal)
    coverage = district_coverage(cleaned_input)
    district_ids = [d for d in coverage["districtIds"] if d in registry.districts_by_id]
    city_district_ids = {d for d in district_ids if d in registry.city_district_ids}
    municipal_district_ids = [d for d in district_ids if d not in registry.city_district_ids]
    municipal_stems = {
        district_stem(registry.districts_by_id[d].name)
        for d in municipal_district_ids
    }

    # 2. Settlements & catalog zones
    settlements: list[SettlementRecord] = []
    seen_settlement_terms: set[str] = set()
    extra_zone_terms: list[str] = []

    def add_settlement(record: SettlementRecord) -> None:
        if record.normalized_name not in seen_settlement_terms:
            seen_settlement_terms.add(record.normalized_name)
            settlements.append(record)

    for place in match_notice_places(cleaned_input):
        add_settlement(place)

    fragments = [part.strip(" .;-–—") for part in _FRAGMENT_SPLIT_RE.split(cleaned_input) if part.strip(" .;-–—")]
    unmatched_fragments: list[str] = []

    for fragment in fragments:
        if _HOUSE_ONLY_RE.match(fragment):
            continue
        if _STREET_PREFIX_RE.match(fragment) or _STREET_POSTFIX_RE.search(fragment):
            unmatched_fragments.append(fragment)
            continue
        if district_coverage(fragment)["districtIds"]:
            # Fragment might still contain an inline street after district name.
            if _STREET_INLINE_RE.search(fragment):
                unmatched_fragments.append(fragment)
            continue

        # Strip inline street tail if user wrote "Грозный ул. Попова" without comma.
        if inline_street := _STREET_INLINE_RE.search(fragment):
            unmatched_fragments.append(fragment[inline_street.start():].strip())
            place_part = fragment[: inline_street.start()].strip()
        else:
            place_part = fragment

        if not place_part:
            continue

        bare_place = _LOCALITY_PREFIX_RE.sub("", place_part).strip()
        folded = place_fold(bare_place)
        canonical = place_fold(_LOCALITY_CASE_FORMS.get(folded, folded))
        matched_places = registry.settlements_by_alias.get(canonical, ())
        if matched_places:
            if municipal_stems:
                filtered = [p for p in matched_places if not p.district_stem or p.district_stem in municipal_stems]
                if filtered:
                    matched_places = tuple(filtered)
            for place in matched_places:
                add_settlement(place)
            continue

        norm = normalize_zone_term(place_part)
        if norm and norm in by_norm and by_norm[norm].kind in {"settlement", "zone"}:
            if norm not in extra_zone_terms and norm not in seen_settlement_terms:
                extra_zone_terms.append(norm)
            continue

        unmatched_fragments.append(fragment)

    # 3. Grozny streets (only if Grozny is mentioned or no other town/municipal district is mentioned)
    mentions_grozny = bool(city_district_ids) or any(
        s.normalized_name == "грозный" or s.district == "городской округ Грозный"
        for s in settlements
    )
    mentions_other_place = bool(municipal_district_ids) or any(
        s.normalized_name != "грозный" and s.district != "городской округ Грозный"
        for s in settlements
    )
    allow_grozny_streets = mentions_grozny or not mentions_other_place

    matched_streets: list[StreetRecord] = []
    seen_street_terms: set[str] = set()

    def add_street_record(record: StreetRecord) -> None:
        if record.normalized_name not in seen_street_terms:
            seen_street_terms.add(record.normalized_name)
            matched_streets.append(record)

    def lookup_streets(kind: str | None, raw_name: str, explicit_district_id: str | None = None) -> bool:
        bare = street_name_key(raw_name)
        if not bare:
            return False
        district_filter = {explicit_district_id} if explicit_district_id else city_district_ids
        candidates: list[StreetRecord] = []
        if kind:
            if explicit_district_id:
                rec = registry.streets_by_term.get(street_term(explicit_district_id, kind, bare))
                if rec is not None:
                    candidates.append(rec)
            else:
                candidates.extend(registry.streets_by_kind_and_name.get((kind, bare), ()))
        else:
            for road_kind in ("street", "lane", "avenue", "highway", "boulevard", "passage"):
                candidates.extend(registry.streets_by_kind_and_name.get((road_kind, bare), ()))
        if district_filter:
            in_district = [c for c in candidates if c.district_id in district_filter]
            if in_district:
                candidates = in_district
        for rec in candidates:
            add_street_record(rec)
        return bool(candidates)

    if allow_grozny_streets:
        # 3a. Reuse notice street parser (handles districts, lanes, parenthetical aliases).
        for street in parse_notice_streets(cleaned_input, include_aliases=True):
            kind = street["kind"]
            district_id = street["districtId"]
            for name_variant in (street["name"], *street.get("aliases", ())):
                lookup_streets(kind, name_variant, explicit_district_id=district_id)

        # 3b. Explicit street markers even without "Грозный" prefix (e.g. "ул. Попова, 14").
        for fragment in fragments:
            _match_street_fragment(fragment, lookup_streets)

        # 3c. Bare street name when Grozny or one of its districts is explicitly mentioned.
        if not matched_streets and mentions_grozny:
            for fragment in unmatched_fragments:
                candidate = _HOUSE_TAIL_RE.sub("", fragment).strip(" .;-–—")
                if not candidate or len(candidate) < 3:
                    continue
                lookup_streets(None, candidate)

    # 4. Assemble ordered unique catalog entries: streets -> specific settlements/zones -> districts -> whole Grozny
    ordered_terms: list[str] = []
    seen_terms: set[str] = set()

    def push(term: str) -> None:
        if term not in seen_terms and term in by_norm:
            seen_terms.add(term)
            ordered_terms.append(term)

    for rec in matched_streets:
        push(rec.normalized_name)

    has_specific_grozny = bool(matched_streets) or bool(city_district_ids) or any(
        s.district == "городской округ Грозный" and s.normalized_name != "грозный"
        for s in settlements
    )

    for place in settlements:
        if place.normalized_name == "грозный" and has_specific_grozny:
            continue
        push(place.normalized_name)

    for term in extra_zone_terms:
        push(term)

    for district_id in district_ids:
        push(district_term(district_id))

    if any(s.normalized_name == "грозный" for s in settlements):
        push("грозный")

    entries = tuple(by_norm[term] for term in ordered_terms[:max_entries])
    return AddressZoneSuggestions(raw_text=cleaned_input, entries=entries)


def _match_street_fragment(
    fragment: str,
    lookup_streets,
) -> None:
    text = fragment.strip()
    kind: str | None = None
    if prefix := _STREET_PREFIX_RE.match(text):
        kind = prefix.lastgroup
        text = text[prefix.end():].strip()
    elif inline := _STREET_INLINE_RE.search(text):
        kind = inline.lastgroup
        text = text[inline.end():].strip()
    elif postfix := _STREET_POSTFIX_RE.search(text):
        kind = postfix.lastgroup
        text = text[: postfix.start()].strip()
    else:
        return

    text = _HOUSE_TAIL_RE.sub("", text).strip(" .;-–—:")
    if not text:
        return

    alias = None
    if qualifier := _PARENTHESES_RE.search(text):
        base = text[: qualifier.start()].strip()
        alias = _extract_parenthetical_alias(qualifier[1], base)
        text = base

    if postfix := _STREET_POSTFIX_RE.search(text):
        kind = postfix.lastgroup or kind
        text = text[: postfix.start()].strip()

    if text:
        lookup_streets(kind, text)
    if alias:
        lookup_streets(kind, alias)
