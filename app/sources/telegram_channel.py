from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from app.domain import ParsedEvent, ParsedOutageSegment
from app.sources.chechenenergo import parse_segments

MOSCOW = ZoneInfo("Europe/Moscow")

_USERNAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,63}$")
_DMY_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b")
_RU_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}
_RU_DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(_RU_MONTHS) + r")(?:\s+(\d{4}))?\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ChannelPost:
    post_id: str
    url: str
    published_at: datetime | None
    event_date: date | None
    text: str
    segments: list[ParsedOutageSegment]


@dataclass(frozen=True)
class CrossCheckReport:
    total_posts: int
    outage_posts: int
    matched_dates: tuple[date, ...]
    dates_only_in_channel: tuple[date, ...]
    dates_only_on_site: tuple[date, ...]


def normalize_channel_username(raw: str) -> str:
    value = raw.strip()
    value = re.sub(r"^https?://(?:t\.me|telegram\.me)/(?:s/)?", "", value, flags=re.IGNORECASE)
    value = value.lstrip("@").split("/", 1)[0].split("?", 1)[0].strip()
    if not _USERNAME_RE.fullmatch(value):
        raise ValueError(f"Invalid Telegram channel username: {raw!r}")
    return value


def extract_post_event_date(text: str, published_at: datetime | None) -> date | None:
    if match := _DMY_DATE_RE.search(text):
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        try:
            return date(year, month, day)
        except ValueError:
            pass
    if match := _RU_DATE_RE.search(text):
        day = int(match.group(1))
        month = _RU_MONTHS[match.group(2).casefold()]
        year = int(match.group(3)) if match.group(3) else (published_at.year if published_at else date.today().year)
        try:
            return date(year, month, day)
        except ValueError:
            pass
    return published_at.date() if published_at else None


def parse_channel_html(
    html: str,
    channel_username: str,
    *,
    tz: ZoneInfo = MOSCOW,
) -> list[ChannelPost]:
    """Разбирает публичную веб-ленту ``https://t.me/s/<channel>`` без MTProto и Bot API."""
    username = normalize_channel_username(channel_username)
    soup = BeautifulSoup(html, "lxml")
    posts: list[ChannelPost] = []

    for msg in soup.select(".tgme_widget_message"):
        data_post = str(msg.get("data-post") or "").strip()
        if not data_post or "/" not in data_post:
            continue
        post_id = data_post.rsplit("/", 1)[1]
        text_el = msg.select_one(".tgme_widget_message_text")
        if text_el is None:
            continue
        for br in text_el.find_all("br"):
            br.replace_with("\n")
        text = text_el.get_text("", strip=False).strip()
        if not text:
            continue

        published_at = None
        time_el = msg.select_one("time[datetime]")
        if time_el and time_el.get("datetime"):
            raw_dt = str(time_el["datetime"]).replace("Z", "+00:00")
            try:
                published_at = datetime.fromisoformat(raw_dt).astimezone(tz)
            except ValueError:
                published_at = None

        event_date = extract_post_event_date(text, published_at)
        segments = parse_segments(event_date, text) if event_date is not None else []
        posts.append(
            ChannelPost(
                post_id=post_id,
                url=f"https://t.me/{username}/{post_id}",
                published_at=published_at,
                event_date=event_date,
                text=text,
                segments=segments,
            )
        )
    return posts


def cross_check_with_site_events(
    posts: Iterable[ChannelPost],
    site_events: Iterable[ParsedEvent],
) -> CrossCheckReport:
    """Сверяет даты отключений из постов Telegram-канала с событиями сайта Чеченэнерго."""
    post_list = list(posts)
    outage_posts = [post for post in post_list if post.segments and post.event_date is not None]
    channel_dates = {post.event_date for post in outage_posts if post.event_date is not None}
    site_dates = {event.event_date for event in site_events if event.segments}
    return CrossCheckReport(
        total_posts=len(post_list),
        outage_posts=len(outage_posts),
        matched_dates=tuple(sorted(channel_dates & site_dates)),
        dates_only_in_channel=tuple(sorted(channel_dates - site_dates)),
        dates_only_on_site=tuple(sorted(site_dates - channel_dates)),
    )


class TelegramChannelSource:
    """Клиент для чтения публичной веб-версии Telegram-канала (``https://t.me/s/<username>``)."""

    def __init__(
        self,
        channel_username: str,
        *,
        timeout: float = 15.0,
        tz: ZoneInfo = MOSCOW,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.channel_username = normalize_channel_username(channel_username)
        self.timeout = timeout
        self.tz = tz
        self._client = client

    @property
    def preview_url(self) -> str:
        return f"https://t.me/s/{self.channel_username}"

    async def fetch_posts(self) -> list[ChannelPost]:
        close_client = False
        client = self._client
        if client is None:
            client = httpx.AsyncClient(
                timeout=self.timeout,
                follow_redirects=True,
                headers={"User-Agent": "chechen-power-notify/1.0"},
            )
            close_client = True
        try:
            response = await client.get(self.preview_url)
            response.raise_for_status()
            return parse_channel_html(response.text, self.channel_username, tz=self.tz)
        finally:
            if close_client:
                await client.aclose()
