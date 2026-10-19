# Smart Traffic Control System — серверная часть

Ветка `bayas-back`. Серверная часть, данные и маршруты.

## Что сделано (этап 20 %, срок 30.10.2026)

| Требование | Где |
|---|---|
| Описание сети (перекрёстки, дороги, длины, скорости, вероятности поворотов) загружается из файла и хранится в БД | `data/network.json`, `app/network_loader.py`, таблицы `networks`, `nodes`, `roads` |
| Учётные записи хранятся в БД, пароли в виде хеша (PBKDF2-SHA256) | таблица `users`, `app/security.py` |
| Запуск, пауза, продолжение, сброс моделирования, ускорение ×1 / ×5 / ×10 (FR-04) | `app/simulation/manager.py`, `/api/simulation/*` |
| После запуска в БД появляется запись о нём, по окончании — итоги | таблица `simulation_runs` |
| Текущее состояние сети передаётся в интерфейс (WebSocket, 2 раза в секунду) | `/ws/state` |
| Состояние сохраняется в БД (снимок каждые 10 с модельного времени) | таблица `run_states` |
| Повторный запуск с тем же `seed` даёт тот же результат | `tests/test_engine.py` |

Вход по логину и паролю и проверка прав по ролям — на этапе 40 %.

## Запуск

Нужны Python 3.11+ и PostgreSQL 14+.

```bash
cd backend
docker compose up -d          # PostgreSQL (или своя установка: БД stc, пользователь stc/stc)
python -m venv .venv
source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env          # при необходимости поправить DATABASE_URL
uvicorn app.main:app --reload
```

- Документация API (можно нажимать кнопки): http://localhost:8000/docs
- Таблицы создаются и сеть загружается автоматически при старте.
- Начальные пользователи: `admin`, `dispatcher`, `analyst` (пароли в `.env`).

Тесты (нужна база `stc_test`, docker compose создаёт её сам):

```bash
pytest -q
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
    "signals": {"I1": {"phase": "NS", "ns": "yellow", "ew": "red", "mode": "fixed"}},
    "vehicles": [{"id": 6, "road": "I2-I1", "pos_m": 249.5, "speed_kmh": 0.0, "x": 300.6, "y": 300.0}],
    "roads": {"I2-I1": {"vehicles": 3, "stopped": 2, "status": "open"}},
    "stats": {"vehicles_in_network": 42, "stopped": 11, "avg_speed_kmh": 36.2, "completed_trips": 1}
  }
}
```

Координаты `x`, `y` — в метрах, `x` растёт на восток, `y` — на юг (как на экране).
Когда моделирование не запущено, `state` = `null`.

## Файл сети `data/network.json`

- `nodes` — 9 перекрёстков `I1…I9` (сетка 3×3, шаг 300 м) и 12 въездов/выездов `N1…N3`, `S1…S3`, `W1…W3`, `E1…E3`.
- `roads` — 24 внутренние дороги (`kind: internal`, id вида `I1-I2`), по одной на въезд (`entry`) и на выезд (`exit`) у каждого граничного узла.
  У дороги: длина 200–400 м, ограничение 40–60 км/ч, вместимость, состояние `open` / `slow` / `closed`.
- `turn_probabilities` — прямо 70 %, направо 15 %, налево 15 %.
- `signal_defaults` — цикл 90 с: зелёный 41 с, жёлтый 3 с, «все красные» 1 с.
- `scenarios` — S1, S2, S3 с интенсивностью на каждом въезде (авто/ч).

При изменении файла и перезапуске сервера в БД добавляется новая версия сети, старые запуски остаются привязаны к своей версии.

## Подключение модуля симуляции

Сервер работает с движком через интерфейс `app/simulation/engine.py`:

```python
class SimulationEngine:
    time: float                    # модельное время, с
    def step(self, dt: float): ... # продвинуть модель на dt секунд
    def get_state(self) -> dict    # состояние в формате выше (поле "state")
    finished: bool                 # сценарий закончился
    def summary(self) -> dict      # итоговые показатели
```

Сейчас подключена упрощённая заглушка `app/simulation/stub_engine.py`: фиксированный цикл светофоров и простое
следование за машиной впереди. Её задача — дать интерфейсу и серверу живые данные до готовности модуля симуляции.
Чтобы подключить настоящий модуль, достаточно поменять одну функцию `create_engine` в `app/simulation/__init__.py`.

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
    simulation/          — интерфейс движка, заглушка, менеджер моделирования
  data/network.json      — описание сети и сценариев
  tests/                 — автоматические тесты
```
