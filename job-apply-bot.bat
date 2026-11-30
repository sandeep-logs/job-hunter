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
echo  JOB APPLY BOT
echo  Open up to 20 applications, highest match score first
echo ============================================================
echo  Opens each job directly in your everyday browser.
echo  Fill it in, submit it manually, then return to the CLI:
echo.
echo    Enter   you submitted it ^(marked Applied^)
echo    s       skip this job    ^(marked Skipped^)
echo    q       save and quit
echo.
echo  Each status and note updates your Excel and Google Sheet
echo  immediately.
echo.

".venv\Scripts\python.exe" -m jobscraper apply --config config.yaml --limit 20 %*
exit /b %ERRORLEVEL%
