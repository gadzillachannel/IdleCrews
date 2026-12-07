; IdleCrews Per-User Windows Installer (Inno Setup 6)
; Installs to %LOCALAPPDATA%\Programs\IdleCrews (ZERO Administrator UAC prompt required!)

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#define AppName "IdleCrews"
#define AppPublisher "Gadzilla Channel"
#define AppURL "https://github.com/gadzillachannel/IdleCrews"
#define AppExeName "IdleCrews.exe"

[Setup]
AppId={{8D6E4A9F-2B7C-4F1D-9E5A-61B8C3D2F401}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=IdleCrews-v{#AppVersion}-windows-setup
SetupIconFile=IdleCrews.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\dist\IdleCrews\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "Launch IdleCrews transparent desktop overlay"
Name: "{group}\{#AppName} (Demo Browser Preview)"; Filename: "{app}\{#AppExeName}"; Parameters: "--preview --mode demo"; Comment: "Open IdleCrews Demo Showcase in browser"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon; Comment: "Launch IdleCrews desktop overlay"

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
