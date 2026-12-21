"""Public, server-rendered schedule. Only the fixed directory can create indexable URLs."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from aiohttp import web
from mako.template import Template

from app.db.models import SourceCheck
from app.miniapp.snapshot import snapshot_day
from app.services.schedule import fresh_snapshot
from app.sources.links import validated_source_url
from app.subscriptions.places import match_notice_places
from app.subscriptions.reference import place_fold, reference_registry

ORIGIN = "https://net-sveta.ru"
BASE = "/otklyucheniya/"
MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
PAGE = Template(filename=str(Path(__file__).with_name("schedule.html")), default_filters=["h"], strict_undefined=True)


@dataclass(frozen=True)
class Place:
    name: str
    where: str
    slug: str
    area: str = ""

    @property
    def path(self) -> str:
        return BASE + (self.slug + "/" if self.slug else "")


CITIES = (
    Place("Грозный", "в Грозном", "grozny", "грозный"),
    Place("Шали", "в Шали", "shali", "шали"),
    Place("Аргун", "в Аргуне", "argun", "аргун"),
    Place("Гудермес", "в Гудермесе", "gudermes", "гудермес"),
    Place("Урус-Мартан", "в Урус-Мартане", "urus-martan", "урус-мартан"),
    Place("Ачхой-Мартан", "в Ачхой-Мартане", "achkhoy-martan", "ачхой-мартан"),
    Place("Курчалой", "в Курчалое", "kurchaloy", "курчалой"),
    Place("Наурская", "в Наурской", "naurskaya", "наурская"),
    Place("Ойсхара", "в Ойсхаре", "oyskhara", "ойсхара"),
    Place("Серноводское", "в Серноводском", "sernovodskoe", "серноводское"),
    Place("Шелковская", "в Шелковской", "shelkovskaya", "шелковская"),
)
# Public slugs are stable even if the spelling in the registry changes.
MUNICIPAL_SLUGS = {
    "ачхой-мартановский": "achkhoy-martanovsky",
    "веденский": "vedensky",
    "грозненский": "groznensky",
    "гудермесский": "gudermessky",
    "итум-калинский": "itum-kalinsky",
    "курчалоевский": "kurchaloevsky",
    "надтеречный": "nadterechny",
    "наурский": "naursky",
    "ножай-юртовский": "nozhay-yurtovsky",
    "серноводский": "sernovodsky",
    "урус-мартановский": "urus-martanovsky",
    "шалинский": "shalinsky",
    "шаройский": "sharoysky",
    "шатойский": "shatoysky",
    "шелковской": "shelkovskoy",
}


def _districts(scope: str) -> list[Place]:
    result = []
    for district in reference_registry().districts:
        if district.scope != scope:
            continue
        slug = MUNICIPAL_SLUGS.get(district.id, district.id)
        stem = district.name.split()[0][:-2]
        where = f"в {stem}ом районе" + (" Грозного" if scope == "city" else "")
        result.append(Place(district.name, where, slug + "-rayon", district.id))
    return result


DIRECTORY = {
    "Города": CITIES,
    "Районы Грозного": _districts("city"),
    "Районы Чечни": _districts("municipal"),
}
PLACES = {"": Place("Чечня", "в Чечне", "")}
PLACES.update((place.slug, place) for group in DIRECTORY.values() for place in group)


async def robots(request: web.Request) -> web.Response:
    return web.Response(text=(
        "User-agent: *\nDisallow: /admin\nDisallow: /api/\nDisallow: /miniapp/\n"
        f"Sitemap: {ORIGIN}/sitemap.xml\n"
    ))


async def sitemap(request: web.Request) -> web.Response:
    urls = "".join(f"<url><loc>{ORIGIN}{p.path}</loc></url>\n" for p in PLACES.values())
    return web.Response(content_type="application/xml", text=(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}</urlset>'
    ))


def _matches(place: Place, row: dict) -> bool:
    if not place.area:
        return True
    registry = reference_registry()
    districts = row.get("districtIds", [])
    if place.area in districts or (place.area == "грозный" and registry.city_district_ids.intersection(districts)):
        return True
    city = registry.settlements_by_term.get(place.area)
    if city and city.district_slug in row.get("fullDistrictIds", []):
        return True

    # Use the map's place matcher to avoid treating «улица Ивана Грозного» as a city.
    title = place_fold(row["title"]).removeprefix("весь ")
    places = match_notice_places(title)
    # A standalone heading like «Шали: ул. Мира» can omit the city marker.
    heading, separator, _ = title.partition(":")
    if separator and not places:
        places = match_notice_places(heading)
    return any(place.area in (p.normalized_name, p.district_slug) for p in places)


def _date(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]}"


def _interval(row: dict) -> str:
    start, end = row["startsAt"], row["endsAt"]
    if not end:
        return f"с {start}, ориентировочно на {row['durationText']}"
    if row.get("endDate"):
        first = _date(date.fromisoformat(row["startDate"]))
        last = _date(date.fromisoformat(row["endDate"]))
        return f"{first} {start} – {last} {end}"
    return f"{start}–{end}"


def _notices(rows: list[dict], place: Place, street: str):
    query = re.sub(r"^(?:ул\.\s*|улица\s+)(?=\S)", "", place_fold(street))
    for row in rows:
        if not _matches(place, row):
            continue
        text = row["title"]
        restrictions = row.get("restrictions")
        if restrictions and restrictions not in text:
            text += " · " + restrictions
        if query and query not in place_fold(text):
            continue
        yield _interval(row), text, validated_source_url(row.get("sourceUrl") or "")


def page_assets(dist: Path, map_path: str) -> dict[str, str]:
    """Reuse the Vite build's hashed files without loading the map bundle."""
    def asset(pattern: str) -> str:
        path = next((dist / "assets").glob(pattern), None)
        return f"{map_path}assets/{path.name}" if path else ""

    return {
        "map_path": map_path,
        "logo": asset("brand-mark-*.svg"),
        "cyrillic": asset("inter-cyrillic-wght-normal-*.woff2"),
        "latin": asset("inter-latin-wght-normal-*.woff2"),
    }


def schedule_page(place: Place, street: str, check: SourceCheck | None, now: datetime, assets: dict) -> web.Response:
    snapshot = fresh_snapshot(check, now)
    today = now.date()
    street = street.strip()[:100]
    days = []
    available = False
    if snapshot and snapshot["from"] <= str(today) <= snapshot["through"]:
        for offset, label in enumerate(("Сегодня", "Завтра", "Послезавтра")):
            day = today + timedelta(days=offset)
            if str(day) > snapshot["through"]:
                break
            rows, complete = snapshot_day(snapshot, day, now)
            if day == today:
                available = complete or bool(rows)
            days.append((label, _date(day), complete, list(_notices(rows, place, street))))

    heading = f"Отключение света {place.where} сегодня"
    title = f"{heading}, {_date(today)} {today.year}"
    description = (
        f"График плановых отключений электричества {place.where} на {_date(today)} и ближайшие дни. "
        "Проверьте улицу и время работ по объявлениям Чеченэнерго."
    )
    html = PAGE.render(
        heading=heading, title=title, description=description, canonical=ORIGIN + place.path,
        place=place, base=BASE, directory=DIRECTORY, street=street, days=days, today=today,
        checked_at=check.checked_at.astimezone(now.tzinfo) if days else None, **assets,
    )
    headers = {"Cache-Control": "no-store"}
    if not available:
        headers["Retry-After"] = "600"
    return web.Response(text=html, status=200 if available else 503, headers=headers, content_type="text/html")
