@echo off
rem Stops all streams ONCE (asks for confirmation first). For testing.
chcp 65001 >nul
cd /d "%~dp0"
apdetecter.exe stop-streams -c config.yaml
pause
