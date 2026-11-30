"""Локальный просмотр собранного интерфейса без Telegram и базы данных."""

import argparse

from aiohttp import web

from app.miniapp.web import create_app

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    web.run_app(create_app(), host="127.0.0.1", port=args.port)
