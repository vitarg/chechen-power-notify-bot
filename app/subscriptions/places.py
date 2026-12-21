from __future__ import annotations

import re

from app.sources.chechenenergo import _LOCALITY_CASE_FORMS
from app.subscriptions.reference import SettlementRecord, district_stem, place_fold, reference_registry

_LOCALITY_PREFIX_RE = re.compile(
    r"^(?:(?:г|с|ст|ст-ца|п|пос|пгт|х|аул|н\.?\s*п)\.\s*"
    r"|(?:г|с|ст|ст-ца|х|п|пос|пгт|города?|городе|село|села|селение|селения"
    r"|станица|станицы|поселок|поселки|поселка|аул|хутор|населенные пункты)\s+)"
)
_STREET_MARKER_RE = re.compile(r"(?:^|\s)(?:ул\.|улиц[аые]\s|пер\.|переулок\s|пр\.|проспект\s|мкр\.|микрорайон\s)")
_RESTRICTION_RE = re.compile(r"(?:^|[\s,(])(?:кроме|исключая|за исключением)\s")
_DISTRICT_HEADING_RE = re.compile(r"\s+(?:муниципальн[а-я]+\s+)?(?:район|р-н)(?:а|е|ов|ах|ы)?$")
_QUALIFIER_PREFIX_RE = re.compile(r"^(?:частично|часть|полностью|целиком|в)\s+")
_TRAILING_PARTIAL_RE = re.compile(r"\s*\(частично\)$|\.$")
_DISTRICT_SPLIT_RE = re.compile(r"\s*,\s*|\s+и\s+")
_ITEM_SPLIT_RE = re.compile(r"\s*,\s*|\s+и\s+")


def match_notice_places(title: str) -> list[SettlementRecord]:
    """Разбирает явно упомянутые населённые пункты по тем же правилам, что и карта.

    Исключает текст после «кроме/исключая», учитывает контекст района и не угадывает
    одноимённые сёла при неоднозначности.
    """
    if not title:
        return []
    registry = reference_registry()
    found: list[SettlementRecord] = []
    seen: set[str] = set()

    for clause in re.split(r"[;\n]", title):
        included = _RESTRICTION_RE.split(place_fold(clause), maxsplit=1)[0]
        districts: list[str] = []
        after_district = False

        included = re.sub(r"(\b(?:район|р-н)(?:а|е|ов|ах|ы)?)\s*[,–—-]\s*", r"\1:", included)
        for part in included.split(":"):
            fragment = part.strip()
            if _DISTRICT_HEADING_RE.search(fragment):
                heading = _DISTRICT_HEADING_RE.sub("", fragment)
                heading = _QUALIFIER_PREFIX_RE.sub("", heading).strip()
                districts = [
                    district_stem(_QUALIFIER_PREFIX_RE.sub("", piece).strip())
                    for piece in _DISTRICT_SPLIT_RE.split(heading)
                    if piece.strip()
                ]
                after_district = True
                continue

            in_list = after_district
            after_district = False
            for raw in _ITEM_SPLIT_RE.split(fragment):
                item = _QUALIFIER_PREFIX_RE.sub("", raw.strip())
                street_match = _STREET_MARKER_RE.search(item)
                name_part = (item[: street_match.start()] if street_match else item).strip()
                typed = bool(_LOCALITY_PREFIX_RE.match(name_part))
                name = _TRAILING_PARTIAL_RE.sub("", _LOCALITY_PREFIX_RE.sub("", name_part)).strip()
                if not name:
                    in_list = False
                    continue
                canonical_name = place_fold(_LOCALITY_CASE_FORMS.get(name, name))
                matches = registry.settlements_by_alias.get(canonical_name)
                if matches and (typed or in_list or name == included):
                    candidates = [
                        candidate
                        for candidate in matches
                        if not districts or not candidate.district_stem or candidate.district_stem in districts
                    ]
                    if len(candidates) == 1:
                        picked = candidates[0]
                        if picked.normalized_name not in seen:
                            seen.add(picked.normalized_name)
                            found.append(picked)
                in_list = street_match is None and (typed or (in_list and bool(matches)))

    return found
