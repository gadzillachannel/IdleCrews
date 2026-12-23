; IdleCrews Per-User Windows Installer (Inno Setup 6)
; Installs to %LOCALAPPDATA%\Programs\IdleCrews (ZERO Administrator UAC prompt required!)

#ifndef AppVersion
  #define AppVersion "1.1.0"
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
ChangesEnvironment=yes

[InstallDelete]
; Remove stale PyInstaller runtime binaries from previous versions cleanly on upgrade
Type: filesandordirs; Name: "{app}\_internal"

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

[UninstallRun]
; Gracefully stop any running overlay and cleanly remove optional IDE hooks (zero external Python required!)
Filename: "{app}\{#AppExeName}"; Parameters: "--uninstall-cleanup"; Flags: runhidden waituntilterminated; RunOnceId: "IdleCrewsCleanupHooks"

[Code]
procedure StopRunningIdleCrews();
var
  ResultCode: Integer;
  PsExe: String;
begin
  // Ask any running IdleCrews instance (overlay.pid custom port + default 47821-47829) to shut down cleanly and release orphaned edge_profile Edge procs + leftover IdleCrews.exe
  PsExe := ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe');
  if (not Exec(
    PsExe,
    '-NoProfile -WindowStyle Hidden -Command "$hit=$false; $ports=@(47821..47829); $pidFile=Join-Path $env:LOCALAPPDATA ''IdleCrews\logs\overlay.pid''; if (Test-Path $pidFile) { try { $pm=Get-Content $pidFile -Raw | ConvertFrom-Json; $cp=[int]$pm.port; if ($cp -ge 1 -and $cp -le 65535 -and ($ports -notcontains $cp)) { $ports=@($cp)+$ports } } catch {} }; foreach ($p in $ports) { try { $c = New-Object System.Net.Sockets.TcpClient; $ar = $c.BeginConnect(''127.0.0.1'', $p, $null, $null); if ($ar.AsyncWaitHandle.WaitOne(120, $false) -and $c.Connected) { $c.Close(); $hit=$true; Invoke-RestMethod -Uri (''http://127.0.0.1:'' + $p + ''/api/overlay/shutdown'') -Method Post -Body ''{}'' -ContentType ''application/json'' -TimeoutSec 2 | Out-Null } else { $c.Close() } } catch {} }; if ($hit) { Start-Sleep -Milliseconds 1500 }; $ip = Get-Process -Name IdleCrews -ErrorAction SilentlyContinue; if ($ip) { $ip | Stop-Process -Force -ErrorAction SilentlyContinue; $ip | Wait-Process -Timeout 5 -ErrorAction SilentlyContinue }; $bp = @(Get-CimInstance Win32_Process -Filter \"Name=''msedge.exe'' OR Name=''chrome.exe'' OR Name=''brave.exe''\" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -and $_.CommandLine -match ''IdleCrews[\\/]+edge_profile'' }); if ($bp.Count -gt 0) { $bp | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep -Milliseconds 350 }"',
    '',
    SW_HIDE,
    ewWaitUntilTerminated,
    ResultCode
  )) or (ResultCode <> 0) then
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM IdleCrews.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  end;
end;

procedure AddAppDirToUserPath(DirToAdd: String);
var
  OldPath: String;
  NormOld, NormDir: String;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OldPath) then
    OldPath := '';
  NormOld := ';' + Uppercase(OldPath) + ';';
  NormDir := ';' + Uppercase(DirToAdd) + ';';
  if Pos(NormDir, NormOld) > 0 then
    Exit;
  if (Length(OldPath) > 0) and (OldPath[Length(OldPath)] <> ';') then
    OldPath := OldPath + ';';
  RegWriteExpandStringValue(HKCU, 'Environment', 'Path', OldPath + DirToAdd);
end;

procedure RemoveAppDirFromUserPath(DirToRemove: String);
var
  OldPath, NewPath, Part, UpTarget: String;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OldPath) then
    Exit;
  UpTarget := Uppercase(DirToRemove);
  NewPath := '';
  while Length(OldPath) > 0 do
  begin
    P := Pos(';', OldPath);
    if P > 0 then
    begin
      Part := Copy(OldPath, 1, P - 1);
      Delete(OldPath, 1, P);
    end
    else
    begin
      Part := OldPath;
      OldPath := '';
    end;
    if (Length(Part) > 0) and (Uppercase(Part) <> UpTarget) then
    begin
      if Length(NewPath) > 0 then
        NewPath := NewPath + ';';
      NewPath := NewPath + Part;
    end;
  end;
  RegWriteExpandStringValue(HKCU, 'Environment', 'Path', NewPath);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    AddAppDirToUserPath(ExpandConstant('{app}'));
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningIdleCrews();
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usUninstall then
  begin
    StopRunningIdleCrews();
  end
  else if CurUninstallStep = usPostUninstall then
  begin
    RemoveAppDirFromUserPath(ExpandConstant('{app}'));
    DataDir := ExpandConstant('{localappdata}\IdleCrews');
    if DirExists(DataDir) then
    begin
      if (not UninstallSilent) and (MsgBox('Also delete cached IdleCrews settings, logs, and isolated browser profile in:' + #13#10 + DataDir + '?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES) then
      begin
        DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;
