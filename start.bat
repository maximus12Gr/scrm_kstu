@echo off
rem Smart Traffic Control System: map + server + traffic model. Double-click to run.
rem This file is ASCII only on purpose: cmd.exe misreads UTF-8 batch files.
setlocal
set PORT=8765

cd /d "%~dp0backend" 2>nul
if errorlevel 1 (
  echo Folder "backend" not found next to start.bat. Run git pull origin main first.
  goto :fail
)

set PY=
py --version >/dev/null 2>&1
if not errorlevel 1 set PY=py
if not defined PY (
  python --version >/dev/null 2>&1
  if not errorlevel 1 set PY=python
)
if not defined PY (
  echo Python not found. Install Python 3.11+ from python.org and tick "Add python.exe to PATH".
  goto :fail
)

docker info >nul 2>&1
if errorlevel 1 (
  echo Docker Desktop is not running. Start Docker Desktop and run start.bat again.
  goto :fail
)
echo Starting PostgreSQL...
docker compose up -d --wait db
if errorlevel 1 (
  echo Could not start PostgreSQL. Check Docker Desktop and port 5432.
  goto :fail
)

set RUN=%PY%
if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv >/dev/null 2>&1
if exist ".venv\Scripts\python.exe" set RUN=".venv\Scripts\python.exe"

echo Installing packages...
%RUN% -m pip install -q -r requirements.txt
if errorlevel 1 (
  echo Could not install packages. Check the internet connection.
  goto :fail
)

set "DATABASE_URL=postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"

echo.
echo Server: http://127.0.0.1:%PORT%/   (stop: Ctrl+C)
start "" cmd /c "timeout /t 5 >/dev/null & start http://127.0.0.1:%PORT%/"
%RUN% -m uvicorn app.main:app --host 127.0.0.1 --port %PORT%
pause
exit /b 0

:fail
pause
exit /b 1
