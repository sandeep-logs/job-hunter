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
echo  Fill up to 20 applications, highest match score first
echo ============================================================
echo  Opens its own Brave window and fills each application up to
echo  the review page. It pauses after every job:
echo.
echo    Enter   you submitted it yourself  ^(marked Applied^)
echo    s       skip this job              ^(marked Skipped^)
echo    q       stop and keep it queued    ^(marked Prepared^)
echo    r       re-read and refill the page
echo    k       remember the answers you typed
echo    c       clear a popup / unlock scrolling
echo.
echo  Each job is stamped in the tracker the moment you answer,
echo  so closing the window or pressing Ctrl+C is safe: the next
echo  run starts at the next Status = New row and never repeats
echo  a job already marked. Run it again later for more than 20.
echo.
echo  Pass --submit to press each site's final Submit button.
echo.

".venv\Scripts\python.exe" -m jobscraper apply --config config.yaml --limit 20 %*
exit /b %ERRORLEVEL%
