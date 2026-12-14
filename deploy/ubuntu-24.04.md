# Деплой на Ubuntu 24.04

## Пакеты

```bash
sudo apt update
sudo apt install -y python3.12-venv python3-pip postgresql postgresql-client git
```

## Пользователь и база

```bash
sudo useradd --system --create-home --home-dir /opt/chechen-power-notify chechen-power
sudo -u postgres createuser chechen_power
sudo -u postgres createdb chechen_power -O chechen_power
sudo -u postgres psql -c "ALTER USER chechen_power WITH PASSWORD 'change-me';"
```

## Приложение

```bash
sudo -u chechen-power git clone <repo-url> /opt/chechen-power-notify
cd /opt/chechen-power-notify
sudo -u chechen-power python3.12 -m venv .venv
sudo -u chechen-power .venv/bin/pip install -e .
sudo -u chechen-power cp .env.example .env
sudo -u chechen-power nano .env
sudo -u chechen-power .venv/bin/alembic upgrade head
```

## systemd

```bash
sudo cp deploy/chechen-power-notify.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now chechen-power-notify
sudo journalctl -u chechen-power-notify -f
```

## Карта в Telegram

По умолчанию работает только бот. Для карты установите Node.js 24 с npm так, чтобы обе команды были доступны системному пользователю `chechen-power`. Если автодеплой уже настроен, обновите серверную копию `deploy.sh` по инструкции ниже.

Привяжите домен к серверу. В `/opt/chechen-power-notify/.env` укажите свой адрес

```dotenv
MINIAPP_URL=https://net-sveta.ru/
MINIAPP_HOST=172.18.0.1
MINIAPP_PORT=18081
```

Это значения для текущего VPS. В другой сети укажите внутренний адрес шлюза Docker в `MINIAPP_HOST` и `reverse_proxy`. Если Caddy работает непосредственно на сервере, можно использовать `127.0.0.1`. Для сайта достаточно публичных портов 80 и 443.

В Cloudflare корневая запись `A` указывает на IPv4 сервера в режиме **DNS only**. Публичного IPv6 на VPS нет, поэтому запись `AAAA` для корня не нужна. HTTPS завершается в Caddy, запросы к Mini App не проходят через кеш Cloudflare. Поддомены `bot.net-sveta.ru` и `bot-test.net-sveta.ru` остаются привязаны к своим Workers. При переносе меняйте только записи корня, сохраняя поддомены и почтовые записи.

Только блок [net-sveta.ru](net-sveta.caddy) в Caddyfile должен направлять запросы на порт приложения. Caddy получает и продлевает [сертификат HTTPS](https://caddyserver.com/docs/automatic-https). Запросы к `/`, `/assets/…`, `/geo/…` и `/api/…` внутри сервера получают префикс `/miniapp`. Путь `/admin/` остаётся без изменений. Vite собирает относительные ссылки. Адрес в Telegram, параметры запроса и фрагмент с данными запуска сохраняются.

На VPS найдите контейнер Caddy и путь к подключённому файлу на хосте. Сохраните резервную копию файла и добавьте в него блок из [net-sveta.caddy](net-sveta.caddy), сохранив настройки остальных сайтов.

```bash
CADDY_CONTAINER=$(sudo docker ps --filter label=com.docker.compose.service=caddy --filter publish=443 --format '{{.Names}}')
sudo docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' "$CADDY_CONTAINER"
```

Первую сборку выполните из каталога проекта с установленными зависимостями Python

```bash
sudo -u chechen-power npm --prefix miniapp ci --include=dev
sudo -u chechen-power npm --prefix miniapp run build
sudo -u chechen-power .venv/bin/alembic upgrade head
sudo docker exec "$CADDY_CONTAINER" caddy validate --config /etc/caddy/Caddyfile &&
  sudo docker exec "$CADDY_CONTAINER" caddy reload --config /etc/caddy/Caddyfile
sudo systemctl restart chechen-power-notify
```

Для пустой базы выполните `/sync` с аккаунта администратора. При смене домена уже работающего бота используются существующие данные, повторная синхронизация не требуется.

## Смена домена и откат

1. До изменений сделайте закрытые копии серверных `.env` и `Caddyfile`, запишите исходную DNS-запись корня и состояние меню и Main App в BotFather. Проверьте свежий архив PostgreSQL в `/var/backups/chechen-power` через `pg_restore --exit-on-error --file=/dev/null`.
2. Проверьте адрес корня в Cloudflare, сертификат Caddy, доступность сайта и `/admin/`. Оставьте привязку `bot.net-sveta.ru` к [Worker Telegram](telegram-worker/wrangler.jsonc) и файл `/etc/chechen-power-notify/telegram-relay.env`. Для API, админки и ответов с авторизацией исключите кеширование. Если используется проксирование Cloudflare, проверьте, что правила зоны не переопределяют `no-store`.
3. Проверьте сборку через тестового бота на отдельном экземпляре веб-приложения с тестовым токеном и изолированной базой. Запускать второй процесс чтения обновлений рабочего бота нельзя. Тестовую подпись нельзя принимать в рабочем API.
4. Проверьте подключение `net-sveta.ru` к рабочему серверу приложения, задайте `MINIAPP_URL=https://net-sveta.ru/` в серверном `.env` и выполните `sudo systemctl restart chechen-power-notify`. Служба обновляет кнопку меню при запуске. Команда `/start` берёт адрес из той же настройки, `/admin` открывает `/admin/` на том же домене. В BotFather проверьте Mini Apps → Menu Button и Main App отдельно.
5. Проверьте меню и кнопку из нового ответа на `/start`, загрузку карты и подписок, сохранение настроек и возврат из админки. Убедитесь, что `/api/outages?date=YYYY-MM-DD` за сегодня по Москве выдаёт свежие данные, а `/api/zones`, `/api/settings` и `/admin/api/me` без авторизации возвращают 401. Проверьте журнал службы. Адреса выведенных из эксплуатации кнопок должны возвращать 410 без перенаправления.

При откате приложения сохраните `MINIAPP_URL=https://net-sveta.ru/`. Если проблема в маршрутах, восстановите в копии текущего Caddyfile только рабочий блок `net-sveta.ru`. Проверьте полученный файл через `sudo docker exec -i "$CADDY_CONTAINER" caddy validate --adapter caddyfile --config -`, подав его на стандартный ввод. Скопируйте содержимое **в существующий файл** на хосте, сверьте с файлом внутри контейнера и выполните `caddy reload` как выше. Повторите проверки кнопок и API. Восстанавливать БД для отката маршрутов не нужно.

## Автодеплой через GitHub Actions

GitHub Actions пропускает проверки и деплой, если push в `main` меняет только файлы `*.md` или содержимое `docs/`.
Если в том же push меняется хотя бы один другой файл, запускается `.github/workflows/deploy.yml`.
Ручной запуск через GitHub Actions доступен независимо от состава изменений.

Перед деплоем GitHub Actions запускает Ruff, Pytest, тесты и сборку карты, затем передаёт SHA проверенного коммита на сервер по SSH.

На сервере deploy-ключ должен быть ограничен forced command и не давать
интерактивный shell. Workflow использует secrets `PROD_HOST`, `PROD_SSH_KEY` и
`PROD_KNOWN_HOSTS` в GitHub environment `production`.

При первой установке и после изменения `deploy/deploy.sh` обновите серверную копию от root

```bash
sudo install -o root -g root -m 0755 deploy/deploy.sh \
  /usr/local/sbin/deploy-chechen-power-notify
```

При заполненном `MINIAPP_URL` скрипт собирает карту перед перезапуском службы. Если сборка прервалась, повторите тот же запуск GitHub Actions. Скрипт заносит SHA и режим карты в локальную конфигурацию Git после успешного перезапуска.

Автодеплой бота сохраняет серверные `.env` и Caddyfile. При смене одного непустого URL на другой повторный деплой того же коммита может пропустить перезапуск. При ручном обновлении Caddyfile сохраните блок `net-sveta.ru` и убедитесь, что другие сайты не направляют запросы на порт приложения.

## Бэкапы

На рабочем VPS уже действует ежедневный таймер `chechen-power-backup.timer` с хранением архивов 14 дней. Для проверки используйте `systemctl list-timers chechen-power-backup.timer` и `journalctl -u chechen-power-backup.service`. Следующий пример с cron предназначен для отдельной установки без этого таймера.

```bash
sudo install -m 0755 scripts/backup_postgres.sh /usr/local/bin/chechen-power-backup
sudo crontab -e
```

Cron:

```text
15 3 * * * /usr/local/bin/chechen-power-backup
```
