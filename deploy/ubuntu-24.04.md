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
MINIAPP_URL=https://power.example.org/miniapp/
MINIAPP_PORT=8080
```

Если Caddy запущен в Docker, укажите в `MINIAPP_HOST` внутренний IP шлюза его сети и используйте этот адрес как цель `reverse_proxy`.

Бот обслуживает `/miniapp/` и `/miniapp/api/outages?date=YYYY-MM-DD` на `127.0.0.1`. На сервере с Caddy добавьте блок своего домена в `/etc/caddy/Caddyfile`. Для автоматического получения сертификата откройте порты 80 и 443. [Документация Caddy](https://caddyserver.com/docs/automatic-https).

```caddyfile
power.example.org {
    encode zstd gzip
    @miniapp path /miniapp /miniapp/*
    reverse_proxy @miniapp 127.0.0.1:8080
}
```

Первую сборку выполните из каталога проекта с установленными зависимостями Python

```bash
sudo -u chechen-power npm --prefix miniapp ci --include=dev
sudo -u chechen-power npm --prefix miniapp run build
sudo -u chechen-power .venv/bin/alembic upgrade head
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
sudo systemctl restart chechen-power-notify
```

В личном чате с ботом отправьте `/sync` с аккаунта администратора. После успешной синхронизации откройте «Открыть приложение» в меню. Пример данных доступен отдельно по адресу `https://power.example.org/miniapp/?demo=1`.

## Автодеплой через GitHub Actions

Workflow `.github/workflows/deploy.yml` запускается после каждого push в `main`.
Перед деплоем он выполняет Ruff, Pytest, тесты и сборку карты, затем передаёт SHA проверенного коммита на сервер по SSH.

На сервере deploy-ключ должен быть ограничен forced command и не давать
интерактивный shell. Workflow использует secrets `PROD_HOST`, `PROD_SSH_KEY` и
`PROD_KNOWN_HOSTS` в GitHub environment `production`.

При первой установке и после изменения `deploy/deploy.sh` обновите серверную копию от root

```bash
sudo install -o root -g root -m 0755 deploy/deploy.sh \
  /usr/local/sbin/deploy-chechen-power-notify
```

При заполненном `MINIAPP_URL` скрипт собирает карту перед перезапуском службы. Если сборка прервалась, повторите тот же запуск GitHub Actions. Скрипт заносит SHA и режим карты в локальную конфигурацию Git после успешного перезапуска.

## Бэкапы

```bash
sudo install -m 0755 scripts/backup_postgres.sh /usr/local/bin/chechen-power-backup
sudo crontab -e
```

Cron:

```text
15 3 * * * /usr/local/bin/chechen-power-backup
```
