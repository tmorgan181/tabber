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
ExtraDiskSpaceRequired=3000000000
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
Source: "..\overrides.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\FONT-LICENSE.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\examples\*"; DestDir: "{app}\examples"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "tabber.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "setup-libraries.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "launch.vbs"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Tabber"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\launch.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\tabber.ico"
Name: "{autodesktop}\Tabber"; Filename: "{sys}\wscript.exe"; Parameters: """{app}\launch.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\tabber.ico"; Tasks: desktopicon

[Run]
; started from Explorer rather than from here: see StartFromExplorer below
Filename: "{win}\explorer.exe"; Parameters: """{app}\launch.vbs"""; Description: "Open Tabber now"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; everything the installer made. Your saved songs are handled in the code below.
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\uv"
Type: filesandordirs; Name: "{app}\uv-cache"
Type: filesandordirs; Name: "{app}\stems"
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\__pycache__"
Type: files; Name: "{app}\setup.log"
Type: files; Name: "{app}\setup-done.flag"
Type: files; Name: "{app}\setup-failed.flag"
Type: files; Name: "{app}\libs.ok"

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

function LibrariesCurrent(app: String): Boolean;
var have, want: AnsiString;
begin
  // Python and the libraries are already there, and the list of libraries hasn't changed since
  Result := False;
  if FileExists(app + '\.venv\Scripts\pythonw.exe') and
     LoadStringFromFile(app + '\libs.ok', have) and LoadStringFromFile(app + '\requirements.txt', want) then
    Result := have = want;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var code, waited: Integer; app: String;
begin
  if CurStep = ssPostInstall then
  begin
    app := ExpandConstant('{app}');
    if LibrariesCurrent(app) then Exit;
    DeleteFile(app + '\setup-done.flag');
    DeleteFile(app + '\setup-failed.flag');
    WizardForm.StatusLabel.Caption := 'Installing Python and the libraries. A window shows the progress; this usually takes 3 to 5 minutes...';
    WizardForm.FilenameLabel.Caption := '';
    WizardForm.ProgressGauge.Style := npbstMarquee;
    // StartFromExplorer: a program started by this installer can't follow the folder links that Python's installer
    // makes (Windows error 448, "untrusted mount point"), so Explorer starts it, and we wait for it to say it is done.
    Exec(ExpandConstant('{win}\explorer.exe'), '"' + app + '\setup-libraries.bat"', '', SW_SHOWNORMAL, ewNoWait, code);
    waited := 0;
    while not (FileExists(app + '\setup-done.flag') or FileExists(app + '\setup-failed.flag')) and (waited < 5400) do
    begin
      Sleep(1000);
      waited := waited + 1;
    end;
    WizardForm.ProgressGauge.Style := npbstNormal;
    if not FileExists(app + '\setup-done.flag') then
      MsgBox('Tabber is installed, but its libraries did not finish downloading.' + #13#10#13#10 +
             'Check your internet connection, then open Tabber from the Start menu. It picks up where this stopped, ' +
             'and does not download again what it already has. Details are in setup.log in the Tabber folder.',
             mbError, MB_OK);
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
