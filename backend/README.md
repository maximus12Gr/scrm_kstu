# Серверная часть

FastAPI обслуживает карту, API моделирования и WebSocket; `TrafficEngine` рассчитывает машины, светофоры и пешеходов.

## Запуск

Нужны Python 3.11+ и Docker Desktop. Штатная база — PostgreSQL 16.

Из корня репозитория выполните `Start-Traffic.cmd` или вручную:

```powershell
docker compose -f backend/docker-compose.yml up -d --wait db
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
$env:DATABASE_URL = "postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Откройте приложение на http://127.0.0.1:8000/ и API на http://127.0.0.1:8000/docs. Для своей базы задайте `DATABASE_URL`; параметры по умолчанию приведены в `.env.example`. Compose пробрасывает PostgreSQL на порт 5433, чтобы не конфликтовать с локальной базой на 5432.

## Данные и интерфейсы

Файл `data/network.json` содержит сеть, сценарии, вероятности поворотов, длительности сигналов и настройки пешеходов. При старте сервер проверяет схему и сохраняет новую версию сети. Запуски ссылаются на конкретную версию; снимки состояния записываются каждые 10 секунд модельного времени, а также при паузе, сбросе и завершении. Для каждого перекрёстка сохраняются очередь, среднее ожидание, скорость подходов и заполненность выходящих дорог.

Вход — `POST /api/auth/login` с JSON `{"username":"...","password":"..."}`; сервер устанавливает HttpOnly cookie сессии. В браузере выйдите через кнопку «Выйти». Демо-пользователи и роли: `admin` (полный доступ), `dispatcher` (управление симуляцией), `analyst` (только чтение). Пароли задаются через `ADMIN_PASSWORD`, `DISPATCHER_PASSWORD`, `ANALYST_PASSWORD` до первого заполнения таблицы `users`. Для стабильной подписи cookie задайте `AUTH_SECRET`.

Основные API:

| Метод | Путь | Назначение |
|---|---|---|
| GET | `/api/network` | Активная версия дорожной сети |
| GET | `/api/scenarios` | Сценарии моделирования |
| POST | `/api/auth/login` | Вход по логину и паролю |
| GET | `/api/auth/me` | Текущий пользователь и роль |
| POST | `/api/auth/logout` | Завершить сессию |
| GET | `/api/simulation/state` | Полное текущее состояние |
| POST | `/api/simulation/start` | Запуск сценария, например `{"scenario":"S1","seed":42,"speed":1,"mode":"adaptive"}` |
| POST | `/api/simulation/pause` | Пауза |
| POST | `/api/simulation/resume` | Продолжение |
| POST | `/api/simulation/reset` | Остановить запуск с сохранением результата |
| POST | `/api/simulation/speed` | Изменить скорость на 1, 5 или 10 |
| GET | `/api/runs` | История запусков |
| GET | `/api/runs/{id}/network` | Версия сети выбранного запуска |
| GET | `/api/runs/{id}/states` | Снимки состояния запуска |
| GET | `/api/settings/signals` | Текущие границы зелёного сигнала |
| PUT | `/api/settings/signals` | Изменить границы (только администратор) |
| WS | `/ws/state` | Текущий поток машин, сигналов и пешеходов |

Все API моделирования требуют действующую сессию. Команды и изменение настроек дополнительно проверяют роль на сервере; скрытие кнопок в браузере не является механизмом защиты.

## Проверки

Из корня:

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q
```

Backend-тесты создают отдельную временную SQLite-базу. Они не меняют пользовательскую базу PostgreSQL.
