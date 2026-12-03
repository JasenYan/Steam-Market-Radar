@echo off
cd /d "%~dp0"
schtasks /end /tn "Steam Market Radar" >nul 2>&1
timeout /t 3 /nobreak >nul
schtasks /run /tn "Steam Market Radar"
if errorlevel 1 (
 echo Restart failed. Check task name in Task Scheduler.
 pause
 exit /b 1
)
timeout /t 5 /nobreak >nul
start "" "http://127.0.0.1:8765"
