; LumiBatt · Inno Setup 安装包脚本
; 用 Inno Setup 7 编译：ISCC.exe installer\LumiBatt.iss
; 一般走 installer\build_installer.ps1 或根目录 打包.bat，不直接手敲。
;
; 设计取舍：
; - per-user 安装（PrivilegesRequired=lowest）；有 D 盘就默认装 D:\LumiBatt，
;   没有 D 盘才回退到 %LOCALAPPDATA%\Programs，全程不弹 UAC。
;   全程不弹 UAC，普通账户也能装；卸载走「设置 → 应用」或安装目录 unins000.exe。
; - 程序自己把配置/日志写在 exe 旁边，per-user 目录天然可写，不需要额外申请权限。
; - 开机自启写 HKCU\...\Run，值名和程序设置页里那个开关完全一致（LumiBatt），
;   所以装完在设置里能看到「已开启」，也能随时关掉。
; - 卸载时只删「指向本安装目录」的那条 Run 值：同一台机器上还跑着绿色版时，
;   不能把绿色版自己的启动项一起删掉。

#define MyAppName "LumiBatt"
#ifndef MyAppVersion
#define MyAppVersion "1.6.26"
#endif
#define MyAppPublisher "LumiBatt contributors"
#define MyAppExeName "LumiBatt.exe"
#define MyAppId "{{7C4E9A21-3B5D-4F8E-A6C2-9D1B7E5F0A34}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoProductName={#MyAppName}
DefaultDirName={code:DefaultInstallDir}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
OutputDir=..\dist\安装包
OutputBaseFilename=LumiBatt-{#MyAppVersion}-Setup
SetupIconFile=..\icons\light\ring_100.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; 不走 RestartManager：ACE-Guard 这类反作弊会占用安装目录里的文件，
; 它不允许被关闭时 Inno 会直接 Abort（静默升级 exit 5）。
; 自己的托盘进程由 PrepareToInstall 里的 taskkill 处理，足够。
CloseApplications=no
RestartApplications=no
SetupLogging=yes
UsePreviousAppDir=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked
Name: "autostart"; Description: "开机时自动启动（可稍后在设置里关闭）"; GroupDescription: "附加任务："

[Files]
Source: "..\dist\LumiBatt\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "无线外设电量托盘"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; Comment: "无线外设电量托盘"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\config.json.bak"

[Code]
const
  UninstallKeepDataMsg = '是否同时删除配置、日志和历史记录？' + #13#10 +
    '选择“否”会保留它们，方便以后重装继续用。';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunValue = 'LumiBatt';

{ 写自启：只在安装时按勾选写入，指向本安装目录 }
procedure EnableAutostart();
begin
  RegWriteStringValue(HKEY_CURRENT_USER, RunKey, RunValue,
    '"' + ExpandConstant('{app}\{#MyAppExeName}') + '" --autostart');
end;

{ 卸载时只删自己写的那条；指向别处（绿色版）就原样保留 }
procedure DisableOwnAutostart();
var
  Data: String;
begin
  if RegQueryStringValue(HKEY_CURRENT_USER, RunKey, RunValue, Data) then
    { Data 形如 "D:\...\LumiBatt.exe"，前面带引号，所以不能拿 Pos=1 判断 }
    if Pos(Lowercase(ExpandConstant('{app}')), Lowercase(Data)) > 0 then
      RegDeleteValue(HKEY_CURRENT_USER, RunKey, RunValue);
end;

function DefaultInstallDir(Param: String): String;
begin
  { 按用户习惯优先 D 盘；没有 D 盘才回退到 per-user 目录。 }
  if DirExists('D:\') then
    Result := 'D:\LumiBatt'
  else
    Result := ExpandConstant('{localappdata}\Programs\LumiBatt');
end;

function InitializeSetup(): Boolean;
begin
  Result := True;
end;

procedure KillRunningApp();
var
  ResultCode: Integer;
begin
  { 升级覆盖时先结束旧实例，否则 exe 被占用会写不进去。
    程序是托盘常驻，没有主窗口，CloseApplications 未必能识别。 }
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#MyAppExeName}',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  KillRunningApp();
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    if WizardIsTaskSelected('autostart') then
      EnableAutostart();
end;

{ 删除配置/日志/历史 }
procedure DeleteUserData();
begin
  DelTree(ExpandConstant('{app}\data'), True, True, True);
  DeleteFile(ExpandConstant('{app}\config.json'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#MyAppExeName}',
      '', SW_HIDE, ewWaitUntilTerminated, ResultCode);

  if CurUninstallStep = usPostUninstall then
  begin
    DisableOwnAutostart();
    { 静默卸载不弹框：默认保留数据，要清就用 /DELETEDATA=1 }
    if UninstallSilent then
    begin
      if ExpandConstant('{param:DELETEDATA|0}') = '1' then
        DeleteUserData();
    end
    else if MsgBox(UninstallKeepDataMsg, mbConfirmation,
                   MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DeleteUserData();
  end;
end;


