@echo off
rem Run this while the AP slate is on air to capture the AP logo.
chcp 65001 >nul
cd /d "%~dp0"
apdetecter.exe capture -c config.yaml logo references\ap_logo.png
pause
