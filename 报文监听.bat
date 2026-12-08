@echo off
chcp 65001 >nul
title LumiBatt · 报文监听
py -3 "%~dp0tools\hid_watch.py" %*
echo.
pause
