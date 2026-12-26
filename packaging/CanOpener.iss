; CanOpener — Windows installer (per-user, no admin rights needed).
; Build: ISCC packaging/CanOpener.iss /DMYVERSION=x.y.z   (from the repo root,
; after `pyinstaller packaging/canopener.spec` and the WebView2 bootstrapper
; download — see .github/workflows/release.yml)
#define MyAppName "CanOpener"
#define MyAppExeName "CanOpener.exe"
#ifndef MYVERSION
  #define MYVERSION "0.0.0"
#endif

[Setup]
AppId={{E5B7A12C-4D3F-4E6A-9C8B-2A1D5E7F0B3C}
AppName={#MyAppName}
AppVersion={#MYVERSION}
AppVerName={#MyAppName} {#MYVERSION}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
MinVersion=10.0
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
OutputDir=out
OutputBaseFilename={#MyAppName}-windows-x64-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; Source paths are relative to this script (packaging/), not the build root
Source: "..\dist\CanOpener\*"; DestDir: "{app}"; Flags: ignoreversion
; Kept in the app folder, not {tmp}: AVs quarantine exes dropped in temp,
; which made the install-time run fail with "CreateProcess code 1392".
; Keeping it also lets the app install the runtime on first launch.
Source: "..\webview2-bootstrapper.exe"; DestDir: "{app}"; DestName: "webview2-bootstrapper.exe"

[Icons]
Name: "{userprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
{ The WebView2 runtime check mirrors app.py's _ensure_webview2: the
  runtime (Evergreen) registers its build under the EdgeUpdate Clients
  per-GUID client keys, per-user (HKCU) or system-wide (HKLM, 64-bit view). }
{ Inno Pascal (RemObjects Pascal Script) const values are scalars only -
  no type annotations, no array literals - so the GUIDs are separate
  string constants. }
const
  GUID1 = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  GUID2 = '{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}';
  GUID3 = '{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}';
  GUID4 = '{65C35B14-6C1D-4122-AC46-7148CC9D6497}';
  MIN_BUILD = '86.0.622.0';

{ True when dotted build pv is at least minBuild, compared numerically
  per component (so 100.0.4891.0 beats 86.0.622.0, unlike string order). }
function BuildAtLeast(pv: String; minBuild: String): Boolean;
var
  s, m: String;
  i, dot, mdot, p, mp: Integer;
begin
  Result := True;
  s := pv;
  m := minBuild;
  for i := 0 to 3 do
  begin
    dot := Pos('.', s);
    if dot > 0 then
    begin
      p := StrToIntDef(Copy(s, 1, dot - 1), 0);
      s := Copy(s, dot + 1, Length(s));
    end
    else
    begin
      p := StrToIntDef(s, 0);
      s := '';
    end;
    mdot := Pos('.', m);
    if mdot > 0 then
    begin
      mp := StrToIntDef(Copy(m, 1, mdot - 1), 0);
      m := Copy(m, mdot + 1, Length(m));
    end
    else
    begin
      mp := StrToIntDef(m, 0);
      m := '';
    end;
    if p < mp then
    begin
      Result := False;
      Exit;
    end;
    if p > mp then
      Exit;
  end;
end;

{ Inno 6.7.1 registers RegQueryStringValue with RootKey: Integer (the HKEY
  script type only exists in later Inno versions), and HKCU/HKLM64 are
  registered as Integer constants, so the parameter must be Integer. }
function HaveRuntimeIn(keyType: Integer; guid: String): Boolean;
var
  pv: String;
begin
  Result := RegQueryStringValue(keyType, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + guid, 'pv', pv)
    and BuildAtLeast(pv, MIN_BUILD);
end;

function HaveWebView2Runtime: Boolean;
begin
  Result := HaveRuntimeIn(HKCU, GUID1) or HaveRuntimeIn(HKLM64, GUID1)
    or HaveRuntimeIn(HKCU, GUID2) or HaveRuntimeIn(HKLM64, GUID2)
    or HaveRuntimeIn(HKCU, GUID3) or HaveRuntimeIn(HKLM64, GUID3)
    or HaveRuntimeIn(HKCU, GUID4) or HaveRuntimeIn(HKLM64, GUID4);
end;

{ The bootstrapper must be a real ~2 MB PE, not a short HTTP error page
  (the dead fwlink once shipped a 94 KB redirect page as the "bootstrapper"). }
function BootstrapperUsable: Boolean;
var
  Path: String;
  FindRec: TFindRec;
begin
  Path := ExpandConstant('{app}\webview2-bootstrapper.exe');
  Result := False;
  if FindFirst(Path, FindRec) then
  begin
    try
      Result := (FindRec.SizeHigh > 0) or (FindRec.SizeLow >= 500000);
    finally
      FindClose(FindRec);
    end;
  end;
end;

{ True when the file is missing or shorter than MinSize bytes - i.e. the
  install is incomplete, which in practice means the AV quarantined it. }
function FileMissingOrSmall(Path: String; MinSize: Integer): Boolean;
var
  FindRec: TFindRec;
begin
  Result := True;
  if FindFirst(Path, FindRec) then
  begin
    try
      Result := (FindRec.SizeHigh = 0) and (FindRec.SizeLow < MinSize);
    finally
      FindClose(FindRec);
    end;
  end;
end;

procedure CheckInstalledFiles;
var
  Msg: String;
begin
  if FileMissingOrSmall(ExpandConstant('{app}\{#MyAppExeName}'), 100000)
    or FileMissingOrSmall(ExpandConstant('{app}\_internal\python312.dll'), 1000000)
  then
  begin
    Msg := 'The CanOpener installation is incomplete: a required file is missing or was removed, which usually means your antivirus software quarantined part of the app.' + #13#10#13#10
      + 'Check your antivirus (for example Windows Security > Protection history), restore the quarantined files or add an exclusion for the CanOpener folder, then run the installer again.';
    MsgBox(Msg, mbError, MB_OK);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  RC: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;

  { The bootstrapper runs here (not in [Run]) so the runtime can be
    verified afterwards and a failure gets an explanation instead of
    only the bootstrapper's own error dialog (0x80040c01). }
  if BootstrapperUsable then
    Exec(ExpandConstant('{app}\webview2-bootstrapper.exe'),
      '--silent --major-version-only --accept-license-terms', '',
      SW_SHOWNORMAL, ewWaitUntilTerminated, RC);

  if not HaveWebView2Runtime then
    MsgBox('The Microsoft Edge WebView2 runtime could not be installed automatically; CanOpener''s window needs it.' + #13#10#13#10
      + 'CanOpener will try again when it starts. If that also fails, install the runtime manually from https://go.microsoft.com/fwlink/p/?LinkId=2124703 and start CanOpener again.' + #13#10#13#10
      + 'If it cannot be installed at all, you can still use CanOpener: run CanOpener.exe --server from a command prompt and open http://127.0.0.1:8321 in your browser.',
      mbInformation, MB_OK);

  CheckInstalledFiles;
end;
