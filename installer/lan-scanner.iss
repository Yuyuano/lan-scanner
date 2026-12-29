; ============================================================================
; LAN Scanner — Inno Setup 安装包脚本
;
; 不要手工填写版本号：请通过 build_installer.py 调用，由它读取
; src/__init__.py 的 __version__ 并传入 /DAppVersion 与 /DAppVersionNumeric。
;
; 手动编译（不推荐，仅用于调试脚本）：
;   "D:\Inno Setup 7\ISCC.exe" /DAppVersion=1.3.0 /DAppVersionNumeric=1.3.0.0 installer\lan-scanner.iss
;
; 依赖：dist\lan-scanner\ 已由 python build.py 生成。
;
; 代码签名（可选，可通过 build_installer.py 的 /DSign* 参数或环境变量启用）：
;   - 安装包与主程序签名由 build_installer.py 在编译前后调用 signtool 完成；
;   - 未配置证书时脚本照常编译，仅产物未签名（Windows 会弹 SmartScreen）。
; ============================================================================

#ifndef AppVersion
  #define AppVersion "0.0.0-dev"
#endif
#ifndef AppVersionNumeric
  #define AppVersionNumeric "0.0.0.0"
#endif

#define AppName "LAN Scanner"
#define AppPublisher "Yuyuan (Yuyuano)"
#define AppURL "https://github.com/Yuyuano/lan-scanner"

[Setup]
; AppId 一旦发布就不要修改，否则升级安装会被当成另一个程序
AppId={{9F883568-7775-4B3B-88BA-4DC020627681}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#AppVersionNumeric}
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersionNumeric}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
DefaultDirName={autopf}\LAN Scanner
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; 默认仅当前用户安装（无需管理员）；安装时可在向导中改为所有用户，
; 也可用命令行 /ALLUSERS 覆盖
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist\installer
OutputBaseFilename=LAN-Scanner-{#AppVersion}-Setup
SetupIconFile=..\assets\lan-scanner.ico
UninstallDisplayIcon={app}\lan-scanner.exe
LicenseFile=..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
AllowNoIcons=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
; 旧版本 Inno Setup 可能没有中文语言文件，存在时才加入
#if FileExists(AddBackslash(CompilerPath) + "Languages\ChineseSimplified.isl")
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\lan-scanner\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; DestName: "README.md"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion

[Dirs]
; 不再给 {app}\output 授 users-modify：在 Program Files 下开一个全用户可写目录
; 等于允许任意本地用户投放可执行文件（提权/持久化风险）。
; 导出结果改由程序写到 %APPDATA%\LAN Scanner\output（见 src/utils/paths.py）。

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\lan-scanner.exe"; WorkingDir: "{app}"; Comment: "LAN device discovery tool"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"; Comment: "Uninstall {#AppName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\lan-scanner.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\lan-scanner.exe"; Description: "{cm:LaunchProgram,LAN Scanner}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 用户导出的文件在 %APPDATA%\LAN Scanner\output，安装目录无需清理
