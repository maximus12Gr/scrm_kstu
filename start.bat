@echo off
chcp 65001 >nul
rem Запуск всего приложения: карта, сервер и модель движения. Двойной клик по файлу.
cd /d "%~dp0backend"

where py >nul 2>nul && (set PY=py) || (set PY=python)
if not exist .venv\Scripts\python.exe (
  echo Создаю виртуальное окружение...
  %PY% -m venv .venv || goto :nopython
)
echo Устанавливаю зависимости...
.venv\Scripts\python.exe -m pip install -q -r requirements.txt || goto :error

rem База SQLite в файле backend\stc.db, PostgreSQL не нужен
set DATABASE_URL=sqlite:///./stc.db

echo Сервер запускается: http://127.0.0.1:8000/  (остановить: Ctrl+C)
start "" cmd /c "timeout /t 5 >nul & start http://127.0.0.1:8000/"
.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
pause
exit /b

:nopython
echo Не найден Python. Установите Python 3.11+ с python.org (галочка "Add python.exe to PATH").
pause
exit /b 1

:error
echo Не удалось установить зависимости. Проверьте интернет.
pause
exit /b 1
