# Chechen Power Notify

Telegram-бот для уведомлений о плановых ограничениях электроснабжения по данным АО "Чеченэнерго".

## MVP

- Источник: `https://chechenenergo.ru/wp-json/tribe/events/v1/events`.
- Бот: aiogram 3.
- База: PostgreSQL.
- Планировщик: APScheduler внутри процесса бота.
- Деплой: Python virtualenv + systemd, без Docker.

## Локальный запуск

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
alembic upgrade head
python -m app.main
```

## Карта отключений

Для просмотра демо достаточно Python 3.12 и Node.js 24 с npm. Выполните из корня проекта

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e .
npm --prefix miniapp ci
npm --prefix miniapp run build
.venv/bin/python -m app.miniapp
```

Откройте [демо карты Грозного](http://127.0.0.1:8080/miniapp/?demo=1). Автономный сервер раздаёт готовую сборку из `miniapp/dist`. Параметр `demo=1` включает пример отключения на локальной геометрии OpenStreetMap.

В Telegram карту открывает кнопка «Открыть приложение». Она показывает объявления Чеченэнерго по Грозному за выбранную дату. Карта знает границы пяти городских районов и закрашивает район, когда объявлено отключение всей его территории. Для отдельных улиц карточка показывает адрес и время из объявления.

Для первого запуска задайте `MINIAPP_URL`, примените миграции и выполните полную синхронизацию командой администратора `/sync`. [Настройка HTTPS и запуска карты](deploy/ubuntu-24.04.md#карта-в-telegram).

## Основные команды

Пользовательские:

```text
/start
/addresses
/add_address
/zones
/history
/help
/delete_me
```

Админские:

```text
/sync
/sync_dry_run
/latest
/stats
/sources
/broadcast
```

## Документация

- [Исходная спецификация MVP](PROJECT_SPEC.md).
- [Нормативные основы базы знаний](docs/knowledge-base-foundations.md) — источник истины для терминологии, жизненного цикла знаний и границ исследовательской работы.
- [Протокол локального корпуса](docs/local-corpus-protocol.md) — формат неизменяемых снимков публикаций, манифест и проверки целостности.
- [Протокол эталонной ручной разметки](docs/gold-annotation-protocol.md) — правила создания локальных train/holdout-сегментов и безопасной фиксации неоднозначностей.
- [Методика baseline-оценки парсера](docs/parser-baseline-methodology.md) — границы, метрики и правила сравнения локального holdout.
- [Baseline текущего парсера](docs/parser-baseline-2026-07-16.md) — агрегированные результаты holdout и каталог наиболее опасных ошибок.
- [Грамматика публикаций Чеченэнерго](docs/chechenenergo-publication-grammar.md) — устойчивые конструкции, правила группировки и сила синтаксических доказательств.
- [Надежность правил извлечения](docs/extraction-rule-reliability.md) — проверка синтаксических оснований на holdout и границы автоматических отношений.
- [Контракт локального прототипа знаний](docs/local-knowledge-prototype-contract.md) — модель запусков, наблюдений, доказательств и кандидатов вне production.
- [Результаты локального прототипа знаний](docs/local-knowledge-prototype-results.md) — покрытие baseline, трассировка candidates и известные ограничения.
- [Правила нормализации сущностей](docs/entity-normalization-rules.md) — безопасные ключи, варианты написания, кандидаты aliases и запрет опасных слияний.
- [Правила альтернативных названий](docs/alias-rules.md) — доказательства alias candidates, омонимы и результаты локальной проверки.
- [Политика уверенности базы знаний](docs/knowledge-confidence-policy.md) — score, очереди проверки, конфликты и границы автоподтверждения.
- [Результаты проверки кандидатов](docs/candidate-verification-results.md) — очереди, отложенная ручная выборка и границы подтвержденного лексического ядра.
- [Сценарии разрешения пользовательских адресов](docs/local-address-resolution-scenarios.md) — контракт локальной проверки адресов, `unknown` и безопасная обработка Алхан‑Чурта с Шатойской.
- [Результаты разрешения пользовательских адресов](docs/local-address-resolution-results.md) — покрытие восьми сценариев, ограничения и необходимые внешние основания.
- [Протокол исторической симуляции](docs/historical-matching-simulation-protocol.md) — replay без будущих знаний, сравниваемые режимы и go/no-go критерии.
- [Результаты исторической симуляции](docs/historical-matching-simulation-results.md) — отрицательный go/no-go, измеренное покрытие и блокеры production-интеграции.
- [Ручные подписки на зоны](docs/manual-zone-subscriptions.md) — отдельный безопасный механизм точных личных подписок без вывода связи адреса с зоной.
- [Протокол официальных адресных источников](docs/official-address-source-protocol.md) — допустимые доказательства из ГАР, локальные снимки и запрет выводов по совпадению строк.
- [Контекст исследования адресов и зон отключений](docs/address-matching-context.md) — текущее состояние матчинга, ограничения, результаты локального анализа архива и следующие исследовательские шаги.
- [Поэтапный план работы с базой знаний](docs/knowledge-base-roadmap.md) — путь от локального корпуса и ручной разметки до теневого режима и постепенного production-запуска.

## Деплой

См. [deploy/ubuntu-24.04.md](deploy/ubuntu-24.04.md).
