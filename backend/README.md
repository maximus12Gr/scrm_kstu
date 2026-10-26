# Smart Traffic Control System — серверная часть

Серверная часть, данные и маршруты (Байас). Сервер связывает все части проекта:

- модель движения Баямана (`src/stcs/core`) — считает машины и светофоры;
- общие файлы настроек `config/` — сеть, сценарии, параметры светофоров;
- карту Досалы (`web/`) — сервер отдаёт её по адресу http://localhost:8765/.

## Что сделано (этап 20 %, срок 30.10.2026)

| Требование | Где |
|---|---|
| Описание сети (перекрёстки, дороги, длины, скорости, вероятности поворотов) загружается из файлов настроек и хранится в БД | `config/*.json`, `app/network_loader.py`, таблицы `networks`, `nodes`, `roads` |
| Учётные записи хранятся в БД, пароли в виде хеша (PBKDF2-SHA256) | таблица `users`, `app/security.py` |
| Запуск, пауза, продолжение, сброс моделирования, ускорение ×1 / ×5 / ×10 (FR-04) | `app/simulation/manager.py`, `/api/simulation/*` |
| После запуска в БД появляется запись о нём, по окончании — итоги | таблица `simulation_runs` |
| Текущее состояние сети передаётся в интерфейс (WebSocket, 2 раза в секунду) | `/ws/state` |
| Состояние сохраняется в БД (снимок каждые 10 с модельного времени) | таблица `run_states` |
| Повторный запуск с тем же `seed` даёт тот же результат | `tests/test_engine.py` |
| Карта показывает движение с сервера, есть кнопки «Пуск», «Пауза», «Сброс», ×1 / ×5 / ×10 | `web/js/server.js` |

Вход по логину и паролю и проверка прав по ролям — на этапе 40 %.

## Запуск

Нужен Python 3.11+ и Docker Desktop с PostgreSQL 14+ для штатного запуска. Схема сети и история запусков сохраняются в PostgreSQL.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env          # Windows: copy .env.example .env
```

Запустите PostgreSQL из папки `backend`:

```bash
docker compose up -d --wait db
```

Для Compose задайте `DATABASE_URL=postgresql+psycopg://stc:stc@127.0.0.1:5433/stc` в `.env`. Для собственной установки укажите её адрес.

```bash
uvicorn app.main:app --port 8765
```

- Приложение (карта и управление моделированием): http://localhost:8765/
- Документация API (можно нажимать кнопки): http://localhost:8765/docs
- Таблицы создаются и сеть из `config/` загружается автоматически при старте.
- Начальные пользователи: `admin`, `dispatcher`, `analyst` (пароли в `.env`).

Тесты используют отдельную базу `stc_test`, которую создаёт Compose. Запускайте из `backend`:

```bash
python -m pytest -q tests ../tests
```

## API

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/api/network` | Сеть: узлы (перекрёстки и въезды) с координатами, дороги |
| GET | `/api/scenarios` | Дорожные ситуации S1, S2, S3 |
| GET | `/api/simulation/status` | Статус: `idle` / `running` / `paused` / `completed`, ускорение, текущий запуск |
| GET | `/api/simulation/state` | Полное текущее состояние (то же, что по WebSocket) |
| POST | `/api/simulation/start` | `{"scenario": "S1", "seed": 42, "mode": "fixed", "speed": 1}` |
| POST | `/api/simulation/pause` | Пауза |
| POST | `/api/simulation/resume` | Продолжить |
| POST | `/api/simulation/reset` | Остановить запуск (итоги сохраняются) и вернуться к исходному состоянию |
| POST | `/api/simulation/speed` | `{"speed": 5}` — допустимо 1, 5, 10 |
| GET | `/api/runs` | Список запусков |
| GET | `/api/runs/{id}` | Запуск и его итоги |
| GET | `/api/runs/{id}/states?from_s=0&limit=100` | Сохранённые снимки состояния |
| WS | `/ws/state` | Поток состояния: сразу при подключении и далее каждые 0,5 с |

Ошибки: `400` — неверные параметры, `409` — команда не подходит к текущему статусу
(например, второй запуск без сброса), `404` — не найдено.

## Формат состояния (для интерфейса)

```json
{
  "type": "state",
  "status": "running",
  "speed": 10,
  "allowed_speeds": [1, 5, 10],
  "run": {"id": 1, "scenario": "S2", "mode": "fixed", "seed": 42, "duration_s": 3600, "model_time_s": 41.3},
  "state": {
    "time_s": 41.3,
    "signals": {"I1": {"phase": "NS_YELLOW", "mode": "fixed"}},
    "vehicles": [{"id": "V6", "road": "R2", "pos_m": 249.5, "speed_kmh": 0.0, "waiting": true, "x": 50.1, "y": 0.0}],
    "roads": {"R2": {"vehicles": 3, "stopped": 2, "avg_speed_kmh": 12.4, "status": "open"}},
    "stats": {"vehicles_in_network": 42, "stopped": 11, "avg_speed_kmh": 36.2, "completed_trips": 1}
  }
}
```

Фазы светофора: `NS_GREEN`, `NS_YELLOW`, `ALL_RED`, `EW_GREEN`, `EW_YELLOW`.
Координаты `x`, `y` — в метрах, `x` растёт на восток, `y` — на юг (как на экране): перекрёстки I1…I9 — сетка с шагом 300 м, въезды вынесены наружу на длину своей дороги.
Когда моделирование не запущено, `state` = `null`.

## Файлы настроек `config/`

Общие для сервера и модели Баямана; проверяет их модуль симуляции (`stcs.core.network`, `stcs.core.scenarios`).

- `network.json` — 9 перекрёстков `I1…I9`, 12 въездов/выездов `E1…E12`, 48 дорог `R1…R48`
  (24 внутренние и 24 граничные). У дороги: длина 200–400 м, ограничение 40–60 км/ч, вместимость,
  состояние `open` / `slow` / `closed`, вероятности поворотов.
- `scenarios.json` — S1, S2, S3: длительность, машин в минуту, `seed`, веса въездов, перекрытия дорог.
- `algorithms.json` — фиксированный план светофоров и параметры машин.

При изменении любого из файлов и перезапуске сервера в БД добавляется новая версия сети, старые запуски остаются привязаны к своей версии.

## Модуль симуляции

Сервер работает с движком через интерфейс `app/simulation/engine.py` (`time`, `step(dt)`, `get_state()`, `finished`, `summary()`).
Его реализует адаптер `app/simulation/bayaman_engine.py` поверх класса `TrafficSimulation` из `src/stcs/core/simulation.py`.
Модель считает время шагами по 1 с; адаптер копит маленькие шаги сервера и выполняет шаг модели, когда набралась секунда.
Пошаговый запуск даёт тот же итог, что и `simulate_traffic` (проверяется в `tests/test_engine.py`).

## Структура

```
backend/
  app/
    main.py              — приложение FastAPI, загрузка сети при старте
    config.py            — настройки (.env)
    db.py, models.py     — подключение к БД и таблицы
    security.py          — хеширование паролей
    network_loader.py    — проверка и загрузка файла сети, начальные пользователи
    schemas.py           — форматы запросов и ответов
    routers/             — network, simulation, ws
    simulation/          — интерфейс движка, адаптер модели Баямана, менеджер моделирования
  tests/                 — автоматические тесты
```

