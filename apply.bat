@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [jobscraper] Virtual environment not found.
  echo [jobscraper] Run:  powershell -ExecutionPolicy Bypass -File setup.ps1
  exit /b 1
)

rem No output redirection here: the apply assistant asks questions in this
rem window and opens a visible browser.
".venv\Scripts\python.exe" -m jobscraper apply --config config.yaml %*
exit /b %ERRORLEVEL%
