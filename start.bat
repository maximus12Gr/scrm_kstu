@echo off
chcp 65001 >nul
rem Запуск всего приложения: карта, сервер и модель движения. Двойной клик по файлу.
cd /d "%~dp0backend"

rem Порт можно поменять здесь, если он занят
set PORT=8765

set PY=
where py >/dev/null 2>/dev/null && set PY=py
if not defined PY where python >/dev/null 2>/dev/null && set PY=python
if not defined PY goto :nopython

rem Виртуальное окружение; если Windows не даёт его создать — используем обычный Python
if not exist .venv\Scripts\python.exe %PY% -m venv .venv >/dev/null 2>nul
if exist .venv\Scripts\python.exe (set RUN=.venv\Scripts\python.exe) else (set RUN=%PY%)

echo Устанавливаю зависимости...
%RUN% -m pip install -q -r requirements.txt || goto :error

rem База SQLite в файле backend\stc.db, PostgreSQL не нужен
set DATABASE_URL=sqlite:///./stc.db

echo Сервер запускается: http://127.0.0.1:%PORT%/  (остановить: Ctrl+C)
start "" cmd /c "timeout /t 5 >/dev/null & start http://127.0.0.1:%PORT%/"
%RUN% -m uvicorn app.main:app --host 127.0.0.1 --port %PORT%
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
