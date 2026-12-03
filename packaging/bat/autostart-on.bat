@echo off
rem Start APDetecter automatically when this Windows user logs in.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\autostart.ps1" -Enable
