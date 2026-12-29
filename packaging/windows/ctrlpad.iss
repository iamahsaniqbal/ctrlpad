; SPDX-License-Identifier: GPL-3.0-or-later
; The installer. For one user, so it never asks for admin rights. Built by build.ps1.

[Setup]
AppId={{6B0C1C1E-3C0B-4E0E-9A56-7C1B0B9E2D41}
AppName=CtrlPad
AppVersion={#Version}
AppPublisher=CtrlPad contributors
AppPublisherURL=https://github.com/iamahsaniqbal/ctrlpad
DefaultDirName={autopf}\CtrlPad
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\..\dist
OutputBaseFilename=CtrlPad-{#Version}-setup
SetupIconFile=ctrlpad.ico
UninstallDisplayIcon={app}\CtrlPad.exe
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[InstallDelete]
; An update must not leave parts of the old version behind.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\CtrlPad\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "..\..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD-PARTY.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\CtrlPad"; Filename: "{app}\CtrlPad.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "CtrlPad"; \
    ValueData: """{app}\CtrlPad.exe"" agent"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\CtrlPad.exe"; Description: "Open CtrlPad"; Flags: nowait postinstall skipifsilent

[Code]
procedure StopCtrlPad;
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im CtrlPad.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  if Code = 0 then
    Sleep(1000);  { until Windows lets go of its files }
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopCtrlPad;
  Result := '';
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if Step = usUninstall then
    StopCtrlPad;
end;
