@echo off
chcp 65001 >nul
cd /d "%~dp0"

where pwsh >nul 2>nul
if errorlevel 1 (
    echo 需要 PowerShell 7（pwsh）才能构建，请先安装：
    echo   winget install Microsoft.PowerShell
    pause
    exit /b 1
)

echo 正在构建 LumiBatt 安装包，首次构建会慢一些……
pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\build_installer.ps1" %*
echo.
pause
