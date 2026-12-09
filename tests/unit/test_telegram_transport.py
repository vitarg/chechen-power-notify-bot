import pytest
from pydantic import ValidationError

from app.bot.transport import create_bot
from app.config import Settings

BOT_CONFIG = {"BOT_TOKEN": "123456:example", "DATABASE_URL": "postgresql+asyncpg://localhost/test"}


async def test_relay_uses_https_with_a_bearer_key_and_without_the_legacy_proxy():
    settings = Settings(
        _env_file=None,
        **BOT_CONFIG,
        TELEGRAM_PROXY_URL="socks5://127.0.0.1:19843",
        TELEGRAM_RELAY_URL="https://bot.example.org/",
        TELEGRAM_RELAY_KEY="relay-key",
    )
    async with create_bot(settings) as bot:
        assert bot.session.proxy is None
        assert bot.session.api.api_url(bot.token, "getUpdates") == "https://bot.example.org/getUpdates"
        assert (await bot.session.create_session()).headers["Authorization"] == "Bearer relay-key"


def test_relay_requires_https_and_a_complete_configuration():
    with pytest.raises(ValidationError, match="HTTPS origin"):
        Settings(_env_file=None, **BOT_CONFIG, TELEGRAM_RELAY_URL="http://bot.example.org")

    settings = Settings(_env_file=None, **BOT_CONFIG, TELEGRAM_RELAY_URL="https://bot.example.org")
    with pytest.raises(ValueError, match="Set both"):
        create_bot(settings)
