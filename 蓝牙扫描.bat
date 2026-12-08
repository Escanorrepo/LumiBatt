@echo off
chcp 65001 >nul
title LumiBatt · 蓝牙扫描
py -3 "%~dp0tools\bt_scan.py" %*
echo.
pause
