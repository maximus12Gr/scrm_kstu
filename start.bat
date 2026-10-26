@echo off
rem Backward-compatible launcher; use the shared Windows startup script.
call "%~dp0Start-Traffic.cmd"
exit /b %errorlevel%
