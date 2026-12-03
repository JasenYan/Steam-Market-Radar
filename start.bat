@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto deps
where python >nul 2>&1
if not errorlevel 1 (
 python -m venv .venv
) else (
 py -3 -m venv .venv
)
if errorlevel 1 goto fail
:deps
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
start "" "http://127.0.0.1:8765"
".venv\Scripts\python.exe" app.py
pause
exit /b
:fail
echo Setup failed. Install Python 3.10+ and check the errors above.
pause
exit /b 1
