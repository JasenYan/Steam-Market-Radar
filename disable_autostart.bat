@echo off
schtasks /end /tn "Steam Market Radar"
schtasks /delete /tn "Steam Market Radar"
pause
