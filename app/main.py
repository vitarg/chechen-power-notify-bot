from __future__ import annotations

import asyncio
import logging

from aiogram import Dispatcher
from aiohttp import web

from app.bot.commands import setup_bot_commands
from app.bot.handlers import include_routers
from app.bot.transport import create_bot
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
    bot = create_bot(settings)
    container = AppContainer(settings=settings, session_factory=session_factory, bot=bot)
    container.log_hub.bind(settings=settings, session_factory=session_factory, bot=bot)
    container.log_hub.install_logging_handler(logging.INFO)

    dispatcher = Dispatcher()
    dispatcher["container"] = container
    include_routers(dispatcher)
    scheduler = create_scheduler(container)
    runner = None
    delivery = None
    try:
        if settings.miniapp_url and not (DIST / "index.html").is_file():
            raise RuntimeError("Missing miniapp/dist/index.html. Build miniapp before enabling MINIAPP_URL.")
        if settings.miniapp_url or settings.admin_token:
            runner = web.AppRunner(create_app(session_factory, source_timezone=settings.timezone, container=container))
            await runner.setup()
            await web.TCPSite(runner, host=settings.miniapp_host, port=settings.miniapp_port).start()
        await container.sync.sync(origin="startup")
        delivery = asyncio.create_task(container.delivery.run())
        scheduler.start()
        await container.log_hub.record_event("INFO", "system", "Бот и админ-панель запущены.")
        while True:
            try:
                await setup_bot_commands(bot, settings.admin_ids, settings.miniapp_url)
                await dispatcher.start_polling(bot)
                break
            except Exception as exc:
                logging.warning("Telegram connection failed (%s), retrying in 20 seconds", type(exc).__name__)
                await asyncio.sleep(20)
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
        if delivery:
            delivery.cancel()
            await asyncio.gather(delivery, return_exceptions=True)
        if runner:
            await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
