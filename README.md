# AI Flight Assistant

Production-oriented ИИ-сервис для поиска и бронирования авиабилетов через диалог на естественном языке.

## О задании

**Спринт 4 / AI Engineer:** у компании уже есть внутренний `booking-service` (аэропорты, рейсы, бронирования по HTTP API), но он не понимает естественный язык. Нужно было сделать ИИ-слой, который:

- принимает запрос пользователя в одном эндпоинте `POST /chat`;
- уточняет недостающие данные и вызывает инструменты к booking API;
- хранит контекст диалога и предпочтения пользователя;
- выдерживает нагрузку (async, семафор LLM, rate limit);
- отдаёт метрики и структурированные логи для эксплуатации;
- поднимается одной командой вместе с booking-service, Prometheus и Grafana;
- покрыт тестами без обращения к реальной модели.

## Что реализовано

| Область | Результат |
|---|---|
| API | `POST /chat`, `GET /health`, `GET /metrics`; Pydantic-контракт `user_id` / `session_id` / `message` → `session_id` / `answer` |
| Агент | аэропорты, поиск рейсов, бронь, список и отмена; уточнение слотов; факты только из booking-service |
| Память | предпочтения по `user_id`, история по `session_id`; изоляция пользователей и сессий |
| Предпочтения | поиск сначала с фильтрами, затем fallback с пометкой несоответствий; явный запрос важнее сохранённого |
| Надёжность | async HTTP; единый `LLMClient` + `asyncio.Semaphore`; `429` + `Retry-After` без вызова LLM |
| Ошибки | бизнес-ошибки booking (404/409/422) → в диалог; инфраструктура (timeout/5xx) → HTTP `502` + `booking_service` |
| Observability | Prometheus + Grafana (5 панелей), свои метрики latency/tokens/tools/booking errors, JSON-логи |
| Тесты | `uv run pytest` на свежем клоне (dependency group `dev`), заглушка LLM + mock booking |
| Поставка | `docker compose up --build`, Dockerfile, `.env.example`, без секретов и без исходников booking-service/agent-cli |

## Результаты проверки

- стек поднимается одной командой; AI-сервис и booking-service доходят до `healthy`;
- живые сценарии с моделью: поиск, бронь, отмена, предпочтения, изоляция пользователей;
- rate limit и семафор LLM подтверждены на заглушке;
- Grafana получает datasource и дашборд через provisioning, панели заполняются после нагрузки;
- тесты: **11 passed** командой `uv run pytest`.

## Архитектура

```text
┌────────────┐     POST /chat      ┌──────────────────────┐
│ agent-cli  │ ──────────────────► │ AI Flight Assistant  │
│ / HTTP     │ ◄────────────────── │ FastAPI + Agent      │
└────────────┘                     └─────────┬────────────┘
                                             │ async tools
                                   ┌─────────▼────────────┐
                                   │ booking-service:8671 │
                                   └──────────────────────┘
┌────────────┐ scrape /metrics     ┌──────────────────────┐
│ Prometheus │ ◄────────────────── │ AI service           │
└─────┬──────┘                     └──────────────────────┘
      │
┌─────▼──────┐
│  Grafana   │  datasource + dashboard via provisioning
└────────────┘
```

Основные компоненты:

| Компонент | Назначение |
|---|---|
| `app/main.py` | FastAPI: `/chat`, `/health`, `/metrics`, rate limit, логи |
| `app/agent/` | Агент с tool-calling и системным промптом |
| `app/clients/llm_client.py` | Единый async LLMClient + `asyncio.Semaphore` |
| `app/clients/booking_client.py` | Async-клиент внутреннего booking API |
| `app/memory/store.py` | Предпочтения по `user_id`, история по `session_id` |
| `app/metrics.py` | Собственные Prometheus-метрики |
| `prometheus/`, `grafana/` | Сбор метрик и дашборд из 5 панелей |

Ключевые решения:

- все факты об аэропортах/рейсах/бронях только из booking-service;
- предпочтения и история — словари в памяти процесса;
- явные условия текущего запроса важнее сохранённых предпочтений;
- при неполном совпадении с предпочтениями агент показывает варианты и поясняет расхождения;
- `429` + `Retry-After` без вызова LLM при превышении rate limit.

## Переменные окружения

Скопируйте `.env.example` → `.env` и заполните значения. Назначение каждой переменной описано в `.env.example`.

Кратко:

| Переменная | Зачем нужна |
|---|---|
| `LLM_API_KEY` | Секрет доступа к LLM API (обязательно) |
| `LLM_BASE_URL` | Базовый URL OpenAI-совместимого API |
| `LLM_MODEL` | Имя модели |
| `LLM_TIMEOUT_SECONDS` | Таймаут вызова LLM |
| `LLM_MAX_CONCURRENT` | Лимит параллельных вызовов LLM |
| `BOOKING_SERVICE_URL` | URL booking-service |
| `BOOKING_SERVICE_TIMEOUT_SECONDS` | Таймаут booking API |
| `RATE_LIMIT` | Лимит частоты `POST /chat` (slowapi) |
| `RATE_LIMIT_RETRY_AFTER_SECONDS` | Заголовок `Retry-After` при 429 |
| `APP_HOST` / `APP_PORT` | Адрес и порт сервиса |
| `LOG_LEVEL` | Уровень JSON-логов |

Реальные секреты в Git не хранятся.

## Подготовка booking-service

Код `booking-service` и `agent-cli` **не входят** в это решение. Перед первым запуском соберите выданный образ:

```bash
cd ../booking-service
docker build -t booking-service:latest .
```

## Запуск

```bash
cp .env.example .env
# укажите LLM_API_KEY и при необходимости другие параметры

docker compose up --build
```

После старта:

| Сервис | URL |
|---|---|
| AI Flight Assistant | http://localhost:8000 |
| OpenAPI AI | http://localhost:8000/docs |
| Health | http://localhost:8000/health |
| Metrics | http://localhost:8000/metrics |
| Booking OpenAPI | http://localhost:8671/docs |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000 (admin / admin) |

Остановка:

```bash
docker compose down
```

Консольный клиент (из выданного стартера, не часть решения):

```bash
uvx --from ../agent-cli ai-flight-chat http://localhost:8000
```

## Пример запроса к POST /chat

```bash
curl -s -X POST http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{
    "user_id": "user-42",
    "session_id": "session-7",
    "message": "Найди прямой рейс из Москвы в Казань на 2026-10-10"
  }'
```

Ответ:

```json
{
  "session_id": "session-7",
  "answer": "..."
}
```

## Тесты

Без обращения к реальному LLM API (заглушка + mock booking).  
Зависимости для тестов в группе `dev` (ставится по умолчанию), Docker собирается с `--no-dev`:

```bash
uv run pytest
```

## Grafana: панели дашборда

Дашборд **AI Flight Assistant** появляется автоматически (provisioning).

1. **Нагрузка и rate limit** — частота HTTP-запросов по эндпоинтам и число ответов `429` за период.
2. **p95 latency** — хвост задержек по эндпоинтам (`ai_request_latency_seconds` и HTTP duration).
3. **Ошибки** — доля `4xx`/`5xx` и ошибки booking-service по `error_type`.
4. **Токены** — расход токенов за выбранный период с разбивкой по моделям.
5. **Инструменты** — число вызовов каждого tool агента за период.

## Известные ограничения

- Предпочтения и история диалогов хранятся в памяти процесса и сбрасываются при рестарте AI-сервиса.
- Состояние бронирований booking-service тоже in-memory и пропадает после перезапуска контейнера.
- Качество диалога зависит от tool-calling выбранной LLM.
- Rate limit считается по IP-адресу клиента.
