; Builds Tabber-Setup-<version>.exe.   iscc /DAppVersion=0.1.0 installer\tabber.iss
; Needs Inno Setup 6 (https://jrsoftware.org/isinfo.php). build.bat does it for you.
#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{BE9D18A2-2476-4BA7-A4BE-802B746BA99C}
AppName=Tabber
AppVersion={#AppVersion}
AppVerName=Tabber {#AppVersion}
DefaultDirName={localappdata}\Programs\Tabber
DefaultGroupName=Tabber
DisableProgramGroupPage=yes
; Installs for the current user only, so there is no admin prompt, and the app can write its saved songs next to itself.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=tabber.ico
UninstallDisplayIcon={app}\tabber.ico
LicenseFile=..\LICENSE
InfoBeforeFile=before.txt
OutputDir=Output
OutputBaseFilename=Tabber-Setup-{#AppVersion}
; Python, torch and the other libraries come to a few GB once unpacked
ExtraDiskSpaceRequired=5000000000
SetupLogging=yes

[Tasks]
Name: desktopicon; Description: "Put a shortcut on the desktop"; Flags: unchecked

[Files]
Source: "..\app.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\detect.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\drums.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\importer.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\run.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\tabber.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\index.html"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\FONT-LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "tabber.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "setup-libraries.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "launch.vbs"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Tabber"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\launch.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\tabber.ico"
Name: "{autodesktop}\Tabber"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\launch.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\tabber.ico"; Tasks: desktopicon

[Run]
Filename: "{sys}\wscript.exe"; Parameters: """{app}\launch.vbs"""; WorkingDir: "{app}"; Description: "Open Tabber now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; everything the installer made. Your saved songs are handled in the code below.
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\uv"
Type: filesandordirs; Name: "{app}\uv-cache"
Type: filesandordirs; Name: "{app}\stems"
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\__pycache__"

[Code]
procedure StopRunningApp;
var code: Integer;
begin
  // the same call the Quit app button makes. Nothing happens if Tabber isn't running.
  Exec(ExpandConstant('{sys}\curl.exe'), '-s -m 3 -X POST -H "X-Tabber: 1" http://127.0.0.1:8000/quit', '', SW_HIDE, ewWaitUntilTerminated, code);
  Sleep(1500);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRunningApp;
  Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var code: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    WizardForm.StatusLabel.Caption := 'Installing Python and the libraries. A window shows the progress; this can take 10 to 20 minutes...';
    WizardForm.FilenameLabel.Caption := '';
    WizardForm.ProgressGauge.Style := npbstMarquee;
    if not Exec(ExpandConstant('{cmd}'), '/c ""' + ExpandConstant('{app}\setup-libraries.bat') + '""',
                ExpandConstant('{app}'), SW_SHOWNORMAL, ewWaitUntilTerminated, code) or (code <> 0) then
      MsgBox('Tabber is installed, but its libraries did not finish downloading.' + #13#10#13#10 +
             'Check your internet connection, then open Tabber from the Start menu. It will pick up where this stopped.',
             mbError, MB_OK);
    WizardForm.ProgressGauge.Style := npbstNormal;
  end;
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningApp;
  Result := True;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    if not UninstallSilent then
      if MsgBox('Also delete your saved songs, edits and copies of your recordings?' + #13#10#13#10 +
                'Choose No to keep them. They stay in the Tabber folder, and a later install finds them again.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(ExpandConstant('{app}\saved'), True, True, True);
end;
