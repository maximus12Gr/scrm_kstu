@echo off
setlocal
cd /d "%~dp0"
set "TRAFFIC_PORT=%~1"
if not defined TRAFFIC_PORT set "TRAFFIC_PORT=8000"
docker info >nul 2>nul
if errorlevel 1 (
  echo Docker Desktop is required. Start Docker Desktop and try again.
  goto failed
)
pushd backend
docker compose up -d --wait db
if errorlevel 1 (
  popd
  echo PostgreSQL could not be started. Check Docker Desktop and port 5433.
  goto failed
)
popd
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if errorlevel 1 (
    python -m venv .venv
  ) else (
    py -3 -m venv .venv
  )
  if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import sys; assert sys.version_info >= (3, 11), 'Python 3.11 or newer is required'"
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt
if errorlevel 1 goto failed
set "DATABASE_URL=postgresql+psycopg://stc:stc@127.0.0.1:5433/stc"
echo.
echo Open http://127.0.0.1:%TRAFFIC_PORT% after the server starts.
echo Keep this window open. Press Ctrl+C to stop the server.
echo.
".venv\Scripts\python.exe" -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port "%TRAFFIC_PORT%"
if errorlevel 1 (
  echo If the port is busy or Windows denies access, try: Start-Traffic.cmd 8500
  goto failed
)
exit /b 0
:failed
echo.
echo Could not start Traffic Control. Check the error above.
pause
exit /b 1
