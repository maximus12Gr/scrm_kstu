# Запуск

## Всё приложение целиком

Карта (Досалы), сервер с базой данных (Байас) и модель движения (Баяман) запускаются одной командой.
Нужен Python 3.11 или новее.

В PowerShell из корневой папки проекта:

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
copy .env.example .env
```

Откройте `backend\.env` и выберите базу данных:

- быстро, без установки чего-либо — SQLite: замените первую строку на `DATABASE_URL=sqlite:///./stc.db`;
- PostgreSQL — `docker compose up -d` (или своя установка: БД `stc`, пользователь `stc`, пароль `stc`).

Запуск:

```powershell
uvicorn app.main:app --reload
```

- http://127.0.0.1:8000/ — карта: выберите сценарий, нажмите «Старт», меняйте ускорение ×1 / ×5 / ×10, ставьте на паузу и сбрасывайте.
- http://127.0.0.1:8000/docs — API сервера.

Подробности — в `backend/README.md`.

## Отдельно модель Баямана

### Требования

- Python 3.10 или новее.
- Пакеты `fastapi` и `uvicorn`.

### Установка и запуск в PowerShell

Из корневой папки проекта:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install fastapi uvicorn
uvicorn stcs.main:app --app-dir src --reload
```

Откройте `http://127.0.0.1:8000/docs` для интерактивной страницы API.

### Основные запросы

- `GET /network` — схема перекрёстков, граничных точек и дорог.
- `GET /scenarios` — три конфигурации дорожных ситуаций.
- `POST /simulate/S1` — запустить сценарий «Обычный день».
- `POST /simulate/S2` — запустить сценарий «Час пик».
- `POST /simulate/S3` — запустить сценарий «Перекрытие дороги».

Ответ запуска содержит количество завершивших маршрут машин, итоговое состояние машин и сводные снимки каждые 10 секунд модельного времени. Сценарии и фиксированный план светофоров настраиваются в `config/scenarios.json` и `config/algorithms.json`.
