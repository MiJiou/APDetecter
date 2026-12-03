@echo off
rem Start APDetecter in the background (no window). Auto-detects vMix or OBS.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\start.ps1" -Config config.yaml
