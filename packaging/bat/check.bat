@echo off
chcp 65001 >nul
cd /d "%~dp0"
apdetecter.exe check -c config.yaml
pause
