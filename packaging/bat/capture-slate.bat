@echo off
rem Run this while an AP slate / color bars is on air to save it as a reference.
chcp 65001 >nul
cd /d "%~dp0"
apdetecter.exe capture -c config.yaml slate
pause
