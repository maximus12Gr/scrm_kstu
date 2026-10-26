# Запуск проекта

Приложение состоит из карты, API моделирования и PostgreSQL. Требуются Python 3.11+ и Docker Desktop. Node.js не нужен.

## Windows

Запустите `Start-Traffic.cmd` из корня проекта. Скрипт дождётся готовности PostgreSQL через Docker Compose, установит Python-зависимости и запустит сервер на `http://127.0.0.1:8000/`. Оставьте окно открытым; остановка сервера — `Ctrl+C`.

## Вручную в PowerShell

Из корня репозитория:

```powershell
docker compose -f backend/docker-compose.yml up -d --wait db
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
$env:DATABASE_URL = "postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

В `.env` можно задать `DATABASE_URL`, `NETWORK_FILE`, `SIM_DT`, `BROADCAST_INTERVAL` и `SNAPSHOT_INTERVAL`. Переменная окружения имеет приоритет над `.env`. Для своей базы PostgreSQL укажите её адрес в `DATABASE_URL`.

## Проверка приложения

- `http://127.0.0.1:8000/` — карта и управление моделированием.
- `http://127.0.0.1:8000/docs` — интерактивная документация API.
- Выберите сценарий, seed и скорость, затем нажмите «Пуск». Для одной и той же ситуации используйте один и тот же seed.
- «Пауза» останавливает модельное время, «Продолжить» возобновляет запуск, «Сброс» сохраняет его результат. История доступна в разделе «Аналитика».
- Проверьте сигналы, машин, пешеходов и сохранение истории после перезапуска согласно [сценарию приёмки](stage-20.md).

## Тесты

Из корня репозитория:

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q
```

Backend-тесты автоматически используют отдельную временную SQLite-базу. Они не затрагивают PostgreSQL с данными приложения.
