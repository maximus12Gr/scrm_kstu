# Запуск проекта

Приложение — карта, сервер моделирования и база данных — запускается на чистом компьютере с Windows.
Нужен только **Python 3.11 или новее**. Docker Desktop и PostgreSQL не обязательны, Node.js не нужен.

## Быстрый запуск (Windows)

1. Установите Python 3.11+ с [python.org](https://www.python.org/downloads/). В установщике отметьте **Add python.exe to PATH**.
2. Скачайте проект: `git clone https://github.com/maximus12Gr/scrm_kstu.git` или на GitHub **Code → Download ZIP** и распакуйте.
3. Дважды щёлкните **`Start-Traffic.cmd`** (или `start.bat`) в корне проекта.

Скрипт сам создаст окружение `.venv`, поставит пакеты (первый раз около минуты), выберет базу данных и свободный порт
и откроет браузер. Вход: `admin / admin123`, `dispatcher / dispatcher123`, `analyst / analyst123`.
Оставьте окно открытым; остановка — `Ctrl+C`.

- **База данных.** Если запущен Docker Desktop, используется PostgreSQL в Docker (порт 5433). Иначе — встроенная SQLite в файле `backend\stc.db`; ничего устанавливать не нужно.
- **Порт.** Первый свободный из 8000, 8765, 9000 (адрес печатается в окне). Свой порт: `Start-Traffic.cmd 8500`.

## Вручную в PowerShell

Из корня репозитория:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
$env:DATABASE_URL = "sqlite:///./stc.db"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765
```

Откройте `http://127.0.0.1:8765/`. В **cmd** вместо `$env:DATABASE_URL = ...` используйте `set DATABASE_URL=sqlite:///./stc.db`.

С PostgreSQL вместо SQLite: `docker compose -f backend/docker-compose.yml up -d --wait db` и
`$env:DATABASE_URL = "postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"`.

В `backend/.env` можно задать `DATABASE_URL`, `NETWORK_FILE`, `SIM_DT`, `BROADCAST_INTERVAL` и `SNAPSHOT_INTERVAL`.
Переменная окружения имеет приоритет над `.env`.

## Ошибки запуска

**Docker: `dockerDesktopLinuxEngine ... The system cannot find the file specified`.** Запустите Docker Desktop и дождитесь готовности Linux engine. Затем повторите команду запуска PostgreSQL:

```powershell
docker compose -f backend/docker-compose.yml up -d --wait db
```

Продолжайте запуск API только после успешного завершения этой команды. Вручную вставленные в PowerShell команды могут выполняться дальше даже после ошибки Docker; тогда API завершится с ошибкой подключения к PostgreSQL на `127.0.0.1:5433`.

**Uvicorn: `[Errno 13] ... bind on address ('127.0.0.1', 8000)`.** Проверьте резервирование TCP-портов Windows:

```powershell
netsh interface ipv4 show excludedportrange protocol=tcp
```

Если 8000 входит в один из диапазонов, выберите порт за их пределами, например 8500. Занятый другим приложением порт также потребует другого номера. Запуск через скрипт: `.\Start-Traffic.cmd 8500`. Если PostgreSQL уже запущен, достаточно выполнить:

```powershell
$env:DATABASE_URL = "postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8500
```

Откройте `http://127.0.0.1:8500/`. Карта и WebSocket используют адрес текущей страницы, поэтому дополнительная настройка интерфейса не нужна.

## Вход и роли

При первом запуске создаются демо-пользователи:

| Логин | Пароль | Права |
|---|---|---|
| `admin` | `admin123` | Управление симуляцией и пределами зелёного |
| `dispatcher` | `dispatcher123` | Управление симуляцией |
| `analyst` | `analyst123` | Просмотр карты, метрик и истории |

Для командной демонстрации задайте свои пароли в `backend/.env` до первого запуска PostgreSQL-данных. Уже созданные записи не перезаписываются переменными окружения. Укажите непредсказуемый `AUTH_SECRET`, если сессии должны оставаться действительными после перезапуска сервера.

## Проверка приложения

- `http://127.0.0.1:8000/` — карта и управление моделированием.
- `http://127.0.0.1:8000/docs` — интерактивная документация API.
- Выберите сценарий, seed и скорость, затем нажмите «Пуск». Для одной и той же ситуации используйте один и тот же seed.
- Войдите под администратором, откройте «Настройки» и задайте границы адаптивного зелёного. На панели управления выберите фиксированный или умный режим.
- Войдите как аналитик и проверьте, что карта и история доступны, а запуск и изменение настроек запрещены.
- «Пауза» останавливает модельное время, «Продолжить» возобновляет запуск, «Сброс» сохраняет его результат. История доступна в разделе «Аналитика».
- В «Аналитике» доступны четыре графика запуска. Чтобы сравнить режимы, последовательно запустите фиксированный, адаптивный и согласованный режимы с одинаковыми ситуацией и seed, затем нажмите «Сброс» после каждого. В блоке сравнения выберите эту ситуацию и скачайте таблицу CSV при необходимости. Подробности FR-18/19/20 приведены в описаниях [40 %](dosaly-40.md) и [60 %](dosaly-60.md).
- Проверьте сигналы, машин, пешеходов и сохранение истории после перезапуска согласно [сценарию приёмки](stage-20.md).

## Тесты

Из корня репозитория установите инструменты браузерных проверок:

```powershell
.\.venv\Scripts\python.exe -m pip install playwright
.\.venv\Scripts\python.exe -m playwright install chromium
```

Если Chromium не удаётся скачать, можно использовать установленный Microsoft Edge: перед запуском тестов задайте `$env:PLAYWRIGHT_CHROMIUM_CHANNEL = "msedge"` (либо `"chrome"` для установленного Google Chrome). Сами графики не требуют Playwright, Node.js или загрузки библиотек из интернета.

Затем выполните:

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests tests -q
```

Backend-тесты автоматически используют отдельную временную SQLite-базу. Они не затрагивают PostgreSQL с данными приложения.
