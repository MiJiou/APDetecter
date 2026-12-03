@echo off
rem Rehearsal: logs what it WOULD do, never switches. Close the window to stop.
chcp 65001 >nul
cd /d "%~dp0"
apdetecter.exe run -c config.yaml --dry-run -v
pause
