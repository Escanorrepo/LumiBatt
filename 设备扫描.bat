@echo off
chcp 65001 >nul
title LumiBatt · 设备扫描
py -3 "%~dp0tools\scan_devices.py" %*
echo.
pause
