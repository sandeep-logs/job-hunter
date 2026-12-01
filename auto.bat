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
echo  Step 1 of 2: scraping, scoring and updating the tracker
echo ============================================================
echo  This takes a few minutes. Progress is printed below and in
echo  logs\run.log; press Ctrl+C to stop.
echo.
".venv\Scripts\python.exe" -m jobscraper run --config config.yaml
if errorlevel 1 (
  echo.
  echo [jobscraper] The scrape failed, so the apply step was not started.
  echo [jobscraper] Fix the error above, or run apply.bat on the existing tracker.
  exit /b 1
)

echo.
echo ============================================================
echo  Step 2 of 2: launching application links
echo ============================================================
echo Arguments after auto.bat go to the apply step:
echo   --limit 5        open at most five applications
echo   --job datadog    one job only
echo.

".venv\Scripts\python.exe" -m jobscraper apply --config config.yaml --limit 20 %*
exit /b %ERRORLEVEL%
