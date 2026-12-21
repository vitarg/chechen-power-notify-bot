from datetime import date

import httpx
import pytest

from app.sources.chechenenergo import ChechenenergoClient, html_to_text, parse_segments


def test_parse_multiple_paragraph_segments() -> None:
    html = """
    <p><strong>с 09.00 до 16.00 –Урус-Мартановский район: </strong>с.Алхан-Юрт, частично с.Старые-Атаги;</p>
    <p><strong>с 09.00 до 16.00-Частично г.Гудермес</strong></p>
    """
    text = html_to_text(html)
    segments = parse_segments(date(2026, 6, 11), text)
    assert len(segments) == 2
    assert segments[0].district == "урус-мартановский"
    assert segments[0].locality == "алхан-юрт"
    assert "старые-атаги" in segments[0].landmarks
    assert segments[1].locality == "гудермес"


def test_parse_street_segment() -> None:
    text = (
        "с 09.00 до 14.00–Часть г. Грозного: ул.Дади Айбики, ул.Мира (частично), "
        "ул.Поповича, Дачные участки (п.Заря);"
    )
    segments = parse_segments(date(2026, 6, 2), text)
    assert len(segments) == 1
    assert segments[0].locality == "грозный"
    assert "мира" in segments[0].streets
    assert "дачные участки" not in segments[0].streets
    assert "дачные участки" in segments[0].landmarks
    assert "заря" in segments[0].landmarks


def test_parse_street_after_prefix_with_alias() -> None:
    text = (
        "с 16.00 до 18.00 Часть г. Грозного: новые МКД по ул.Сулейманова "
        "(Новаторов) и частный сектор района Палестинских домов"
    )
    segments = parse_segments(date(2026, 7, 10), text)
    assert len(segments) == 1
    assert segments[0].district is None
    assert segments[0].locality == "грозный"
    assert "сулейманова" in segments[0].streets
    assert "новаторов" in segments[0].streets


def test_parse_multiple_settlements_in_district_segment() -> None:
    text = "с 08.00 до 18.00-Шалинский район: с.Агишты, с.Герменчук, с.Сержень-Юрт, с.Автуры, частично г.Шали;"
    segments = parse_segments(date(2026, 7, 1), text)
    assert len(segments) == 1
    assert segments[0].district == "шалинский"
    assert segments[0].locality == "агишты"
    assert "герменчук" in segments[0].landmarks
    assert "сержень-юрт" in segments[0].landmarks
    assert "автуры" in segments[0].landmarks
    assert "шали" in segments[0].landmarks
    assert "частично г.шали" not in segments[0].landmarks


def test_parse_settlement_inside_city_as_landmark() -> None:
    text = "с 10:00 до 13:00- Часть г.Грозного: п.Алхан-Чурт;"
    segments = parse_segments(date(2026, 7, 1), text)
    assert len(segments) == 1
    assert segments[0].locality == "грозный"
    assert segments[0].landmarks == ["алхан-чурт"]


def test_district_only_segment_has_no_landmarks() -> None:
    text = "с 09.00 до 17.00-Веденский район"
    segments = parse_segments(date(2026, 7, 1), text)
    assert len(segments) == 1
    assert segments[0].district == "веденский"
    assert segments[0].locality is None
    assert segments[0].landmarks == []


def test_split_multiple_times_in_one_paragraph() -> None:
    text = (
        "с 09.00 до 14.00–Часть г. Грозного: ул.Мира; "
        "с 10.00 до 13.00-Часть г. Гудермеса"
    )
    segments = parse_segments(date(2026, 6, 2), text)
    assert len(segments) == 2
    assert segments[0].locality == "грозный"
    assert segments[1].locality == "гудермес"


@pytest.mark.parametrize(
    "zone,expected_locality,expected_landmarks",
    [
        ("Часть г. Аргуна: ул. Мира", "аргун", []),
        ("Часть г. Урус-Мартана: ул. Кадырова", "урус-мартан", []),
        ("Часть города Курчалоя: ул. Ленина", "курчалой", []),
        ("Часть г. Шелковской", "шелковская", []),
        ("Часть г. Ойсхары: ул. Садовая", "ойсхара", []),
        ("В г. Грозном: часть п. Алхан-Чурта", "грозный", ["алхан-чурт"]),
        ("Наурский район: часть ст. Наурской", None, ["ст. наурская"]),
        ("Урус-Мартановский район: часть с. Алхан-Юрта", "алхан-юрт", []),
    ],
)
def test_parse_normalizes_locality_case_forms(zone, expected_locality, expected_landmarks) -> None:
    [parsed] = parse_segments(date(2026, 7, 1), f"с 09:00 до 16:00 — {zone}")
    assert parsed.locality == expected_locality
    assert parsed.landmarks == expected_landmarks


def test_continuations_stop_at_exclusions_and_unknown_time():
    text = (
        "с 09:00 до 16:00 — Часть г.Грозного:\n"
        "пос.Новые Алды, кроме с.Самашки;\n"
        "13:00–15:00 — с.Валерик\n"
        "с 15:30 на 1,5-2 часа — с.Янди"
    )
    first, second = parse_segments(date(2026, 12, 2), text)
    assert "кроме с.Самашки" in first.raw_zone
    assert "Валерик" not in first.raw_zone
    assert first.landmarks == ["новые алды"]
    assert second.locality == "янди" and second.duration_text == "1,5–2 часа"


def test_parse_filters_technical_facilities_house_numbers_and_sentence_junk_from_landmarks() -> None:
    text = (
        "с 09:00 до 16:00 — Часть г. Грозного: "
        "гор.Энергетиков, гор.МЧС, 20 участок, ТП-124, КТП-45, ПС-110 кВ Южная, "
        "ВЛ-10кВ, фидер 4, СЗО, СОШ № 15, школа № 3, детский сад № 12, больница, "
        "котельная № 2, МКД 14, д. 5, 108, частный сектор, "
        "без света останутся абоненты, запитанные от подстанции"
    )
    [parsed] = parse_segments(date(2026, 12, 3), text)
    assert parsed.landmarks == ["энергетиков", "мчс", "20 участок"]


def _calendar_event(event_id: int) -> dict:
    return {"id": event_id, "start_date": "2026-11-30", "description": "с 09:00 до 12:00 г. Грозный: ул. Мира"}


async def _fetch_pages(pages: list[dict]):
    def respond(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        return httpx.Response(200, json=pages[page - 1])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        client = ChechenenergoClient("https://calendar.example/events", client=http)
        return await client.fetch_events(date(2026, 11, 30), date(2026, 12, 30))


async def test_consistent_calendar_pages_and_explicit_empty_calendar_are_complete():
    pages = [{"events": [_calendar_event(i)], "total_pages": 2, "total": 2} for i in (1, 2)]
    assert [event.external_id for event in await _fetch_pages(pages)] == ["1", "2"]
    assert await _fetch_pages([{"events": [], "total": 0, "total_pages": 0}]) == []


@pytest.mark.parametrize(
    "pages",
    [
        [{"message": "temporary failure"}],
        [{"events": [], "total_pages": 1, "total": 2}],
        [{"events": [], "total_pages": 2, "total": 2}],
        [{"events": [_calendar_event(1)], "total_pages": 2, "total": 2}] * 2,
    ],
)
async def test_incomplete_calendar_response_does_not_publish_a_successful_snapshot(pages):
    with pytest.raises(ValueError):
        await _fetch_pages(pages)


async def test_backup_telegram_channel_parses_preview_html_and_cross_checks_site() -> None:
    from app.domain import ParsedEvent
    from app.sources.telegram_channel import (
        TelegramChannelSource,
        cross_check_with_site_events,
        normalize_channel_username,
        parse_channel_html,
    )

    assert normalize_channel_username("@chechenenergo_official") == "chechenenergo_official"
    assert normalize_channel_username("https://t.me/s/chechenenergo_official/") == "chechenenergo_official"
    with pytest.raises(ValueError):
        normalize_channel_username("not a valid channel!")

    html = """
    <div class="tgme_widget_message" data-post="chechenenergo/101">
      <div class="tgme_widget_message_text">
        Плановые ограничения на 04.12.2026:<br>
        с 09:00 до 16:00 — Веденский район: с. Дарго, с. Белгатой
      </div>
      <time datetime="2026-12-03T12:00:00+00:00"></time>
    </div>
    <div class="tgme_widget_message" data-post="chechenenergo/102">
      <div class="tgme_widget_message_text">Уважаемые абоненты, оплатите счета вовремя.</div>
      <time datetime="2026-12-03T13:00:00+00:00"></time>
    </div>
    """

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        source = TelegramChannelSource("@chechenenergo", client=http)
        posts = await source.fetch_posts()

    assert len(posts) == 2
    assert posts[0].post_id == "101"
    assert posts[0].url == "https://t.me/chechenenergo/101"
    assert posts[0].event_date == date(2026, 12, 4)
    assert len(posts[0].segments) == 1
    assert posts[0].segments[0].district == "веденский"
    assert posts[1].segments == []

    # Parse direct HTML too and cross-check against a site event on Dec 3
    parsed_direct = parse_channel_html(html, "chechenenergo")
    site_event = ParsedEvent(
        external_id="1",
        title="Ограничения 03.12.2026",
        url="https://chechenenergo.ru/event/1/",
        rest_url=None,
        published_at=None,
        modified_at=None,
        event_date=date(2026, 12, 3),
        raw_text="с 09:00 до 16:00 — с. Валерик",
        content_hash="h",
        segments=parse_segments(date(2026, 12, 3), "с 09:00 до 16:00 — с. Валерик"),
    )
    report = cross_check_with_site_events(parsed_direct, [site_event])
    assert report.total_posts == 2
    assert report.outage_posts == 1
    assert report.dates_only_in_channel == (date(2026, 12, 4),)
    assert report.dates_only_on_site == (date(2026, 12, 3),)
    assert report.matched_dates == ()


@pytest.mark.parametrize("bad", [
    {"total": None}, {"total_pages": None}, {"total_pages": 21}, {"total": 2},
    {"next_rest_url": "https://calendar.example/events?page=2"},
])
async def test_unverified_calendar_end_rejects_entire_poll(bad):
    with pytest.raises(ValueError):
        await _fetch_pages([{"events": [_calendar_event(1)], "total": 1, "total_pages": 1, **bad}])


async def test_blank_html_fetches_card_without_following_external_redirect_and_keeps_neighbors():
    async def respond(request):
        if request.url.host == "calendar.example":
            blank = {**_calendar_event(1), "description": "<p></p>", "url": "https://chechenenergo.ru/event/1"}
            return httpx.Response(200, json={"events": [blank, _calendar_event(2)], "total": 2, "total_pages": 1})
        assert request.url.host == "chechenenergo.ru"
        return httpx.Response(302, headers={"location": "https://outside.example/"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as http:
        source = ChechenenergoClient("https://calendar.example/events", client=http)
        unknown, good = await source.fetch_events(date(2026, 11, 30), date(2026, 12, 30))
    assert unknown.external_id == "1" and not unknown.schedule_complete
    assert good.external_id == "2" and good.schedule_complete


def test_cancellation_and_unconfirmed_midnight_hold_the_card():
    from app.sources.chechenenergo import parse_event_payload

    raw = _calendar_event(42)
    assert not parse_event_payload({**raw, "title": "Работы отменены"}).segments
    raw.update(description="с 23:00 до 02:00 с. Валерик")
    assert not parse_event_payload(raw).segments
    raw.update(description="с 23:00 до 02:00 следующего дня с. Валерик")
    event = parse_event_payload(raw)
    assert event.schedule_complete and event.segments[0].locality == "валерик"
