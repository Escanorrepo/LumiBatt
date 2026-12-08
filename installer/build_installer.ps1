<#
LumiBatt（外设电量）· 一键构建（PyInstaller onedir + Inno Setup 安装包）

用法（Windows 上请用 PowerShell 7）：
    pwsh -NoProfile -ExecutionPolicy Bypass -File installer\build_installer.ps1
    ... -SkipApp        跳过 PyInstaller，只用现有 dist\LumiBatt 重新压安装包
    ... -Portable      额外压一个免安装 zip

产物：
    dist\LumiBatt\                       绿色版目录（双击 LumiBatt.exe）
    dist\安装包\LumiBatt-x.y.z-Setup.exe  真正的安装包（per-user，不弹 UAC）
#>
[CmdletBinding()]
param(
    [switch]$SkipApp,
    [switch]$Portable
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Py   = $env:LUMIBATT_PYTHON
if (-not $Py) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $Py = $cmd.Source }
}
if (-not $Py -or -not (Test-Path -LiteralPath $Py)) {
    throw "找不到 Python；请把 python 加进 PATH，或设置 LUMIBATT_PYTHON 指向 python.exe"
}
$Dist = Join-Path $Root "dist"
$AppDir = Join-Path $Dist "LumiBatt"

function Step($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

# 版本号以入口文件为唯一来源，避免 iss / 程序里各写一份对不上
$pyw = Join-Path $Root "PeripheralBatteryQt.pyw"
$verLine = Select-String -LiteralPath $pyw -Pattern 'APP_VERSION\s*=\s*"([\d.]+)"'
if (-not $verLine) { throw "读不到 APP_VERSION：$pyw" }
$Version = $verLine.Matches[0].Groups[1].Value
# 版本号规则：主.次.修订；像微信 8.0.1 那样不补零，99 之后进位成 1.7.0。
# Inno / 文件属性要的是纯数字，所以再算一份 1.6.7.0。
$parts = @($Version.Split('.') + @('0', '0', '0'))[0..2]
$VerNums = @([int]$parts[0], [int]$parts[1], [int]$parts[2], 0)
$VersionNum = ($VerNums -join '.')
Write-Host "LumiBatt v$Version（文件属性 $VersionNum）  →  $Root"

# 文件属性模板按 APP_VERSION 重写，避免 version_info.txt 与程序里各写一份还写歪
$vfile = Join-Path $Root "build\version_info.txt"
$vtpl = @"
# UTF-8
# 由 installer/build_installer.ps1 按 PeripheralBatteryQt.pyw 的 APP_VERSION 重写，
# 手改会被下次打包覆盖。版本号规则：主.次.修订，修订段三位补零（1.6.007）。
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($($VerNums -join ', ')),
    prodvers=($($VerNums -join ', ')),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [
          StringStruct('CompanyName', 'LumiBatt contributors'),
          StringStruct('FileDescription', 'LumiBatt - 无线外设电量托盘'),
          StringStruct('FileVersion', '$Version'),
          StringStruct('InternalName', 'LumiBatt'),
          StringStruct('LegalCopyright', 'MIT License'),
          StringStruct('OriginalFilename', 'LumiBatt.exe'),
          StringStruct('ProductName', 'LumiBatt'),
          StringStruct('ProductVersion', '$Version')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"@
Set-Content -LiteralPath $vfile -Value $vtpl -Encoding UTF8

# 依赖目录：优先 LUMIBATT_LIBS，其次项目内 libs；都没有就走 pip 的 site-packages
$LibsDir = $env:LUMIBATT_LIBS
if (-not $LibsDir) { $LibsDir = Join-Path $Root "libs" }
if (-not (Test-Path -LiteralPath $LibsDir)) { $LibsDir = "" }

if (-not $SkipApp) {
    Step "跑单元测试（不通过就不打包）"
    $libs = $LibsDir
    if ($libs -and (Test-Path -LiteralPath $libs)) {
        $env:PYTHONPATH = "$libs;$libs\PySide6;$libs\bin"
    }
    & $Py -m unittest discover -s (Join-Path $Root "tests") -t $Root
    if ($LASTEXITCODE -ne 0) { throw "单元测试没通过，已停止打包" }

    Step "PyInstaller 打包（onedir）"
    if (-not (Test-Path -LiteralPath $Py)) { throw "找不到 Python：$Py" }

    # PySide6 放在项目 libs 时，三处都要进 PATH；pip 安装则不必
    $libs = $LibsDir
    if ($libs -and (Test-Path -LiteralPath $libs)) {
        $env:PYTHONPATH = "$libs;$libs\PySide6;$libs\bin"
    }

    if (Test-Path -LiteralPath $AppDir) { Remove-Item -LiteralPath $AppDir -Recurse -Force }

    & $Py -m PyInstaller --noconfirm --clean `
        --distpath $Dist --workpath (Join-Path $Root "build\pyi") `
        (Join-Path $Root "build\LumiBatt.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 失败（exit $LASTEXITCODE）" }

    Step "补运行时资源（PyInstaller 不管这些）"
    Copy-Item -LiteralPath (Join-Path $Root "icons") -Destination $AppDir -Recurse -Force
    $dataDir = Join-Path $AppDir "data"
    New-Item -ItemType Directory -Force -Path $dataDir | Out-Null
    Copy-Item -LiteralPath (Join-Path $Root "data\models.json") -Destination $dataDir -Force
    Copy-Item -LiteralPath (Join-Path $Root "LICENSE") -Destination $AppDir -Force
    Copy-Item -LiteralPath (Join-Path $Root "THIRD_PARTY_NOTICES.md") -Destination $AppDir -Force
    Copy-Item -LiteralPath (Join-Path $Root "licenses") -Destination $AppDir -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $Root "使用说明.txt") -Destination $AppDir -Force

    # 绝不能把开发机的配置/日志/历史带给别人
    foreach ($junk in @("config.json", "config.json.bak", "data\app.log", "data\history.jsonl")) {
        $p = Join-Path $AppDir $junk
        if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Force }
    }
}

if (-not (Test-Path -LiteralPath (Join-Path $AppDir "LumiBatt.exe"))) {
    throw "没有找到 dist\LumiBatt\LumiBatt.exe，先跑一次不带 -SkipApp 的构建"
}

Step "Inno Setup 生成安装包"
$isccCandidates = @("D:\Tools\InnoSetup7\ISCC.exe")
foreach ($base in @($env:LOCALAPPDATA, $env:ProgramFiles, ${env:ProgramFiles(x86)})) {
    if ($base) { $isccCandidates += (Join-Path $base "Programs\Inno Setup 7\ISCC.exe") }
    if ($base) { $isccCandidates += (Join-Path $base "Inno Setup 7\ISCC.exe") }
}
$isccCandidates = @($isccCandidates | Where-Object { Test-Path -LiteralPath $_ })

if (-not $isccCandidates) {
    throw "找不到 ISCC.exe。装一个 Inno Setup 7，或把路径加进脚本里的 `$isccCandidates。"
}
$ISCC = $isccCandidates[0]

$iss = Join-Path $PSScriptRoot "LumiBatt.iss"
& $ISCC "/Qp" "/DMyAppVersion=$Version" $iss
if ($LASTEXITCODE -ne 0) { throw "ISCC 编译失败（exit $LASTEXITCODE）" }

$setup = Join-Path $Dist ("安装包\LumiBatt-$Version-Setup.exe")
if (-not (Test-Path -LiteralPath $setup)) { throw "安装包没生成：$setup" }

if ($Portable) {
    Step "压免安装 zip"
    $zip = Join-Path $Dist ("LumiBatt-$Version-便携版.zip")
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Compress-Archive -Path (Join-Path $AppDir "*") -DestinationPath $zip -CompressionLevel Optimal
}

Step "完成"
$exeSize = [math]::Round((Get-Item -LiteralPath (Join-Path $AppDir "LumiBatt.exe")).Length / 1MB, 1)
$setSize = [math]::Round((Get-Item -LiteralPath $setup).Length / 1MB, 1)
Write-Host ("绿色版目录 : {0}（exe {1} MB）" -f $AppDir, $exeSize)
Write-Host ("安装包     : {0}（{1} MB）" -f $setup, $setSize) -ForegroundColor Green
if ($Portable) { Write-Host ("便携版 zip : {0}" -f $zip) }
