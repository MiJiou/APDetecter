@echo off
rem Run for real with a visible window (closing the window stops it).
chcp 65001 >nul
cd /d "%~dp0"
apdetecter.exe run -c config.yaml -v
pause
