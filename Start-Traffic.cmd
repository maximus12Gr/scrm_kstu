@echo off
rem Smart Traffic Control System - one-click start on a clean Windows computer.
rem Needs only Python 3.11+. Uses PostgreSQL in Docker when Docker Desktop runs,
rem otherwise the built-in SQLite database (backend\stc.db). ASCII only on purpose.
setlocal
cd /d "%~dp0"
set "TRAFFIC_PORT=%~1"

rem --- Python ---
set "PY="
py -3 --version >NUL 2>NUL
if not errorlevel 1 set "PY=py -3"
if not defined PY python --version >NUL 2>NUL
if not defined PY if not errorlevel 1 set "PY=python"
if not defined PY (
  echo Python 3.11 or newer is required: https://www.python.org/downloads/
  echo During installation tick "Add python.exe to PATH".
  goto failed
)
if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  %PY% -m venv .venv
)
set "RUN=.venv\Scripts\python.exe"
if not exist "%RUN%" set "RUN=%PY%"
%RUN% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 'Python 3.11 or newer is required')"
if errorlevel 1 goto failed
echo Installing packages (first start takes a minute)...
%RUN% -m pip install -q -r backend\requirements.txt
if errorlevel 1 (
  echo Could not install packages. Check the internet connection.
  goto failed
)

rem --- Database: PostgreSQL in Docker if available, otherwise SQLite ---
set "DATABASE_URL=sqlite:///./stc.db"
docker info >NUL 2>NUL
if errorlevel 1 goto sqlite
pushd backend
docker compose up -d --wait db
set "DOCKER_RC=%errorlevel%"
popd
if not "%DOCKER_RC%"=="0" goto sqlite
set "DATABASE_URL=postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"
echo Database: PostgreSQL in Docker (port 5433).
goto port
:sqlite
echo Database: SQLite file backend\stc.db (Docker Desktop is not running - that is fine).

rem --- Port: the given one, or the first free of 8000, 8765, 9000 ---
:port
if defined TRAFFIC_PORT goto start
for %%P in (8000 8765 9000) do (
  if not defined TRAFFIC_PORT (
    %RUN% -c "import socket; socket.socket().bind(('127.0.0.1', %%P))" >NUL 2>NUL && set "TRAFFIC_PORT=%%P"
  )
)
if not defined TRAFFIC_PORT (
  echo Ports 8000, 8765 and 9000 are busy. Start with another one: Start-Traffic.cmd 8500
  goto failed
)

:start
echo.
echo Server: http://127.0.0.1:%TRAFFIC_PORT%/
echo Logins: admin/admin123, dispatcher/dispatcher123, analyst/analyst123
echo Keep this window open. Press Ctrl+C to stop the server.
echo.
start "" cmd /c "timeout /t 6 >NUL & start http://127.0.0.1:%TRAFFIC_PORT%/"
pushd backend
%RUN:.venv=..\.venv% -m uvicorn app.main:app --host 127.0.0.1 --port %TRAFFIC_PORT%
set "RC=%errorlevel%"
popd
if not "%RC%"=="0" (
  echo If the port is busy or Windows denies access, try: Start-Traffic.cmd 8500
  goto failed
)
exit /b 0

:failed
echo.
echo Could not start Traffic Control. Check the message above.
pause
exit /b 1
