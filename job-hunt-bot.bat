@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [jobscraper] Virtual environment not found.
  echo [jobscraper] Run:  powershell -ExecutionPolicy Bypass -File setup.ps1
  exit /b 1
)

echo.
echo ============================================================
echo  JOB HUNT BOT
echo  Find, filter and score new jobs, then update the tracker
echo ============================================================
echo  Reads every enabled source, scores each job against the CV
echo  and writes the Google Sheet plus the Excel backup.
echo.
echo  Takes a few minutes; progress is printed below and in
echo  logs\run.log. Press Ctrl+C to stop.
echo.
echo  Extra arguments go to the scraper, for example:
echo    --source greenhouse     one source only
echo    --limit 5               cap jobs per source
echo    --dry-run               fetch and score, write nothing
echo.

".venv\Scripts\python.exe" -m jobscraper run --config config.yaml %*
exit /b %ERRORLEVEL%
