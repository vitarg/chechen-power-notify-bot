from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiohttp import ClientSession

from app.config import Settings


class TelegramRelaySession(AiohttpSession):
    def __init__(self, url: str, key: str) -> None:
        super().__init__(api=TelegramAPIServer(base=f"{url}/{{method}}", file=f"{url}/file/{{path}}"))
        self.authorization = f"Bearer {key}"

    async def create_session(self) -> ClientSession:
        session = await super().create_session()
        session.headers["Authorization"] = self.authorization
        return session


def create_bot(settings: Settings) -> Bot:
    relay_url = settings.telegram_relay_url
    relay_key = settings.telegram_relay_key.get_secret_value() if settings.telegram_relay_key else ""
    if bool(relay_url) != bool(relay_key):
        raise ValueError("Set both TELEGRAM_RELAY_URL and TELEGRAM_RELAY_KEY")
    if relay_url:
        return Bot(token=settings.bot_token, session=TelegramRelaySession(relay_url, relay_key))
    return Bot(token=settings.bot_token, session=AiohttpSession(proxy=settings.telegram_proxy_url or None))
