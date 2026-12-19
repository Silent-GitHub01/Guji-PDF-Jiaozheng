; ============================================================================
;  古籍扫描页自动纠偏工具 · Inno Setup 6 安装包脚本
;
;  由 packaging\build_windows.ps1 -Installer 调用：
;    ISCC.exe /DAppVersion=1.0.0 /DFileVersion=1.0.0.0 packaging\installer.iss
;
;  要求：Inno Setup 6.3+（ArchitecturesAllowed=x64compatible）
;        dist\AncientBookDeskew.dist\ 已由 Nuitka 生成
; ============================================================================

#define AppName "丹梁 · 古籍纠偏"
#define AppExeName "AncientBookDeskew.exe"
#define AppPublisher "风正好扬帆"

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif
#ifndef FileVersion
  #define FileVersion "1.0.0.0"
#endif
#ifndef DistDir
  #define DistDir "..\dist\AncientBookDeskew.dist"
#endif

[Setup]
; AppId 一经发布不可修改，否则升级安装会被当成两个不同产品
AppId={{6E2C1F5A-8D4B-4C1E-9F3A-2B7C5D9E4A61}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppCopyright=Copyright (C) 2026 {#AppPublisher}
DefaultDirName={autopf}\AncientBookDeskew
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
AllowNoIcons=yes
OutputDir=..\dist\installer
OutputBaseFilename=AncientBookDeskew-{#AppVersion}-setup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#FileVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}

[Languages]
; Inno Setup 6 官方安装包不含简体中文语言文件，故默认用英文向导（应用名/快捷方式仍为中文）。
; 如果已安装非官方中文语言包（Languages\ChineseSimplified.isl），把下面两行替换为：
;   Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\SELF_TEST.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"
Name: "{group}\使用说明"; Filename: "{app}\README.md"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只清理安装目录；用户设置与日志在 %APPDATA%，卸载时保留（见 packaging\README.md）
Type: dirifempty; Name: "{app}"
