from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiohttp import web

from app.bot.commands import setup_bot_commands
from app.bot.handlers import include_routers
from app.config import get_settings
from app.db.session import create_session_factory
from app.jobs.scheduler import create_scheduler
from app.miniapp.web import DIST, create_app
from app.services.container import AppContainer


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    settings = get_settings()
    session_factory = create_session_factory(settings.database_url)
    bot = Bot(token=settings.bot_token)
    container = AppContainer(settings=settings, session_factory=session_factory, bot=bot)

    dispatcher = Dispatcher()
    dispatcher["container"] = container
    include_routers(dispatcher)
    scheduler = create_scheduler(container)
    runner = None
    try:
        if settings.miniapp_url:
            if not (DIST / "index.html").is_file():
                raise RuntimeError("Missing miniapp/dist/index.html. Build miniapp before enabling MINIAPP_URL.")
            runner = web.AppRunner(create_app(session_factory, source_timezone=settings.timezone))
            await runner.setup()
            await web.TCPSite(runner, host=settings.miniapp_host, port=settings.miniapp_port).start()
        await setup_bot_commands(bot, settings.admin_ids, settings.miniapp_url)
        scheduler.start()
        await dispatcher.start_polling(bot)
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
        if runner:
            await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
