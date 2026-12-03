@echo off
chcp 65001 >nul
cd /d %~dp0
python -m apdetecter run -c config-vmix.yaml -v
pause
