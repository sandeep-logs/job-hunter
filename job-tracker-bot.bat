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
echo  JOB TRACKER BOT
echo  Reconcile the tracker with everything the Apply Bot wrote
echo ============================================================
echo  Re-reads the Google Sheet, resolves each row's Status across
echo  the All Jobs / New Today / Applied tabs, refreshes those tabs
echo  and rewrites the local Excel backup. No job board is fetched,
echo  so this finishes in a few seconds.
echo.
echo  Run it after an application session, or any time the Excel
echo  copy looks out of date. Status is owned in the Google Sheet:
echo  edit it there, then run this to pull the change into Excel.
echo.

".venv\Scripts\python.exe" -m jobscraper sync --config config.yaml %*
exit /b %ERRORLEVEL%
