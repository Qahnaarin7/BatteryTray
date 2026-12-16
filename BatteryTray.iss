#ifndef AppSource
#define AppSource "dist\BatteryTray.exe"
#endif
#define AppVersion "1.1.0"
[Setup]
AppId=BatteryTray.Qahnaarin7
AppName=BatteryTray
AppVersion={#AppVersion}
AppPublisher=Qahnaarin7
AppPublisherURL=https://github.com/Qahnaarin7/BatteryTray
DefaultDirName={localappdata}\Programs\BatteryTray
DefaultGroupName=BatteryTray
DisableProgramGroupPage=yes
AllowNoIcons=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
MinVersion=10.0
WizardStyle=modern
SetupIconFile=battery.ico
UninstallDisplayIcon={app}\BatteryTray.exe
OutputBaseFilename=BatteryTray-Setup-{#AppVersion}-x64
Compression=lzma2/fast
VersionInfoVersion={#AppVersion}.0
CloseApplications=yes
RestartApplications=no
[Languages]
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"
[CustomMessages]
uk.Startup=Запускати BatteryTray разом із Windows
en.Startup=Start BatteryTray with Windows
uk.Existing=BatteryTray уже працює. Вийдіть із програми через меню в треї та натисніть «Повторити».
en.Existing=BatteryTray is running. Exit it from the system tray and click Retry.
[Tasks]
Name: "startup"; Description: "{cm:Startup}"; Flags: unchecked
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
[Files]
Source: "{#AppSource}"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{autoprograms}\BatteryTray"; Filename: "{app}\BatteryTray.exe"
Name: "{autodesktop}\BatteryTray"; Filename: "{app}\BatteryTray.exe"; Tasks: desktopicon
[Run]
Filename: "{app}\BatteryTray.exe"; Description: "{cm:LaunchProgram,BatteryTray}"; Flags: nowait postinstall skipifsilent
[Code]
const
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
function OwnStartup: Boolean;
var
  Value: String;
begin
  Result := RegQueryStringValue(HKCU, RunKey, 'BatteryTray', Value) and
    (CompareText(Value, ExpandConstant('"{app}\BatteryTray.exe"')) = 0);
end;
function InitializeSetup: Boolean;
begin
  Result := True;
  if WizardSilent then Exit;
  while CheckForMutexes('Local\WirelessDeviceBatteryTray') do begin
    if MsgBox(CustomMessage('Existing'), mbInformation, MB_RETRYCANCEL) = IDCANCEL then begin
      Result := False;
      Exit;
    end;
  end;
end;
procedure InitializeWizard;
var
  Value: String;
begin
  if not WizardSilent and RegQueryStringValue(HKCU, RunKey, 'BatteryTray', Value) and (Value <> '') then
    WizardSelectTasks('startup');
end;
procedure CurStepChanged(Step: TSetupStep);
begin
  if Step = ssPostInstall then begin
    if WizardIsTaskSelected('startup') then
      RegWriteStringValue(HKCU, RunKey, 'BatteryTray', ExpandConstant('"{app}\BatteryTray.exe"'))
    else if OwnStartup then
      RegDeleteValue(HKCU, RunKey, 'BatteryTray');
  end;
end;
procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if (Step = usUninstall) and OwnStartup then
    RegDeleteValue(HKCU, RunKey, 'BatteryTray');
end;

