@echo off
setlocal
cd /d "%~dp0"

if not exist "logs" mkdir "logs"
if not exist ".venv\Scripts\python.exe" (
  echo [jobscraper] Virtual environment not found.
  echo [jobscraper] Run:  powershell -ExecutionPolicy Bypass -File setup.ps1
  exit /b 1
)

echo [jobscraper] Running silently; progress goes to logs\scheduler.log
".venv\Scripts\python.exe" -m jobscraper run --config config.yaml %* >> "logs\scheduler.log" 2>&1
exit /b %ERRORLEVEL%
