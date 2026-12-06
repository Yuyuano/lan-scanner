; ============================================================================
; LAN Scanner — Inno Setup 安装包脚本
;
; 不要手工填写版本号：请通过 build_installer.py 调用，由它读取
; src/__init__.py 的 __version__ 并传入 /DAppVersion 与 /DAppVersionNumeric。
;
; 手动编译（不推荐，仅用于调试脚本）：
;   "D:\Inno Setup 7\ISCC.exe" /DAppVersion=1.1.1 /DAppVersionNumeric=1.1.1.0 installer\lan-scanner.iss
;
; 依赖：dist\lan-scanner\ 已由 python build.py 生成。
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
; 所有用户安装时安装目录不可写；给普通用户开放 output\ 以便导出扫描结果
Name: "{app}\output"; Permissions: users-modify

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\lan-scanner.exe"; WorkingDir: "{app}"; Comment: "LAN device discovery tool"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"; Comment: "Uninstall {#AppName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\lan-scanner.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\lan-scanner.exe"; Description: "{cm:LaunchProgram,LAN Scanner}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 仅当 output\ 为空时删除；用户导出的文件保留
Type: dirifempty; Name: "{app}\output"
