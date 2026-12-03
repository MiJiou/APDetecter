@echo off
rem Show live values only, never switches. Close the window to stop.
chcp 65001 >nul
cd /d "%~dp0"
apdetecter.exe monitor -c config.yaml
pause
