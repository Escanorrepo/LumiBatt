@echo off
chcp 65001 >nul
title 键鼠电量 · 报文采样
cd /d "%~dp0"

echo.
echo  接下来 60 秒，请一直晃动鼠标。
echo  如果要解码别的设备，就同时操作那台设备。
echo.
echo  采样是只读的，不会向设备写入任何数据。
echo  开始后请不要关闭这个窗口。
echo.
pause

py -3 "%~dp0tools\sniffer.py" --seconds 60 --save

echo.
echo  采样结束，结果已写入 docs\sniff_dump.json
echo  把这个文件留着，或直接告诉助手"采完了"。
echo.
pause
