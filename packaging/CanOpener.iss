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
; Source paths are relative to this script (packaging/), not the build root.
; recursesubdirs is REQUIRED: without it Inno copies only the top level of
; dist\CanOpener (CanOpener.exe) and skips the _internal tree entirely,
; which left python312.dll out of the installer (LoadLibrary error 126 at
; launch, "installation incomplete" check firing at post-install).
Source: "..\dist\CanOpener\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
; Kept in the app folder, not {tmp}, so the app can install the runtime on
; first launch if the install-time run doesn't get a chance to.
Source: "..\webview2-bootstrapper.exe"; DestDir: "{app}"; DestName: "webview2-bootstrapper.exe"
; B5: the Microsoft component notices (VC++ runtime + WebView2) live beside
; the app in the install folder.
Source: "windows-notices.md"; DestDir: "{app}"; DestName: "NOTICES.md"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
{ The WebView2 runtime check mirrors app.py's _ensure_webview2.
  Per the Microsoft docs "Distribute your app and the WebView2 Runtime"
  (learn.microsoft.com/microsoft-edge/webview2/concepts/distribution,
  updated 2026-10), on 64-bit Windows a per-machine runtime registers pv
  in the 32-bit registry view (the WOW6432Node tree - Microsoft's own
  deployment sample searches HKLM with Win64=no), while a per-user install
  registers under HKCU. Checking only one view reports an installed
  runtime as missing, so the bootstrapper runs anyway and fails with a
  0x8004xxxx error; every view is checked below. }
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
  script type only exists in later Inno versions), and HKCU/HKCU32/
  HKLM32/HKLM64 are all registered as Integer constants, so the parameter
  must be Integer. }
function HaveRuntimeIn(keyType: Integer; guid: String): Boolean;
var
  pv: String;
begin
  Result := RegQueryStringValue(keyType, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\' + guid, 'pv', pv)
    and BuildAtLeast(pv, MIN_BUILD);
end;

function HaveWebView2Runtime: Boolean;
begin
  { HKCU/HKCU32 = per-user installs (64-bit / 32-bit views of HKCU),
    HKLM32/HKLM64 = per-machine installs (32-bit / 64-bit views of
    HKLM). The runtime registers pv under any of them. }
  Result := HaveRuntimeIn(HKCU, GUID1) or HaveRuntimeIn(HKCU32, GUID1)
    or HaveRuntimeIn(HKLM32, GUID1) or HaveRuntimeIn(HKLM64, GUID1)
    or HaveRuntimeIn(HKCU, GUID2) or HaveRuntimeIn(HKCU32, GUID2)
    or HaveRuntimeIn(HKLM32, GUID2) or HaveRuntimeIn(HKLM64, GUID2)
    or HaveRuntimeIn(HKCU, GUID3) or HaveRuntimeIn(HKCU32, GUID3)
    or HaveRuntimeIn(HKLM32, GUID3) or HaveRuntimeIn(HKLM64, GUID3)
    or HaveRuntimeIn(HKCU, GUID4) or HaveRuntimeIn(HKCU32, GUID4)
    or HaveRuntimeIn(HKLM32, GUID4) or HaveRuntimeIn(HKLM64, GUID4);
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

procedure CurStepChanged(CurStep: TSetupStep);
var
  RC: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;

  { The bootstrapper runs here (not in [Run]) so the runtime can be
    verified afterwards and a failure gets an explanation. It runs only
    when the runtime is really missing, with the exact command the
    Microsoft docs document: "/silent /install" (single dash, that
    order, no other flags). The bootstrapper rejects unrecognized or
    mis-ordered parameters with the 0x8004xxxx error family -
    0x80040c01 is listed in Microsoft's current error-code table as
    "installation or update files are missing or corrupt" (which is
    also what an unverifiable or blocked runtime download produces). }
  if (not HaveWebView2Runtime) and BootstrapperUsable then
    Exec(ExpandConstant('{app}\webview2-bootstrapper.exe'),
      '/silent /install', '',
      SW_SHOWNORMAL, ewWaitUntilTerminated, RC);

  if not HaveWebView2Runtime then
    MsgBox('The Microsoft Edge WebView2 runtime could not be installed automatically; CanOpener''s window needs it. It downloads from Microsoft, so the PC needs an internet connection.' + #13#10#13#10
      + 'CanOpener will try again when it starts. If that also fails, install the runtime manually from https://go.microsoft.com/fwlink/p/?LinkId=2124703 and start CanOpener again.' + #13#10#13#10
      + 'If it cannot be installed at all, you can still use CanOpener: run CanOpener.exe --server from a command prompt and open http://127.0.0.1:8321 in your browser.',
      mbInformation, MB_OK);
end;

{ P2-1: the uninstall removes only the install folder ({app}); CanOpener's
  data (the database, the downloaded data and the startup error log, see
  desktop.py's data_dir) lives in a separate per-user folder,
  {localappdata}\CanOpener. The uninstall must offer to delete it too,
  showing its size so the user knows what they are deleting. Inno has no
  post-uninstall confirm UI ([UninstallRun] commands run without one), so
  the confirm and the delete happen here, at the start of the usUninstall
  step - after the standard confirm page, before the app files are
  removed. A silent uninstall has no wizard to confirm on, so it leaves
  the data alone. }

{ Recursive size of a directory tree, in bytes. Ok is False when the
  directory does not exist; a directory that exists but cannot be
  enumerated still reports as present (size unknown). The five reserved
  device names are skipped: DirExists answers True for them. }
function DataDirSizeBytes(const Path: String; var Ok: Boolean): Int64;
var
  FindRec: TFindRec;
  Name, Sub: String;
  Total: Int64;
begin
  Total := 0;
  Ok := DirExists(Path);
  if not Ok then
    Exit;
  if FindFirst(Path + '\*', FindRec) then
  begin
    try
      repeat
        Name := FindRec.Name;
        if (Name <> '.') and (Name <> '..')
          and (Name <> 'CON') and (Name <> 'PRN') and (Name <> 'AUX')
          and (Name <> 'NUL') then
        begin
          Sub := Path + '\' + Name;
          if DirExists(Sub) then
          begin
            Total := Total + DataDirSizeBytes(Sub, Ok);
          end
          else
          begin
            Total := Total + (Int64(FindRec.SizeHigh) shl 32) + FindRec.SizeLow;
          end;
        end;
      until not FindNext(FindRec);
    finally
      FindClose(FindRec);
    end;
  end;
end;

{ Int64 to string without relying on float formatting. }
function BigToStr(V: Int64): String;
var
  A: Int64;
  D: Integer;
  S: String;
begin
  S := '';
  A := V;
  if A = 0 then
  begin
    Result := '0';
    Exit;
  end;
  while A >= 10 do
  begin
    D := Integer(A mod 10);
    A := A div 10;
    S := IntToStr(D) + S;
  end;
  Result := IntToStr(Integer(A)) + S;
end;

{ Bytes to a size the user can read: GB with one decimal, else MB / KB. }
function DataSizeText(const Bytes: Int64): String;
var
  Mb, Gb10: Int64;
begin
  if Bytes >= 1073741824 then
  begin
    Mb := Bytes div 1048576;
    Gb10 := Mb * 10 div 1024;
    Result := BigToStr(Gb10 div 10) + '.' + BigToStr(Gb10 mod 10) + ' GB';
  end
  else if Bytes >= 1048576 then
    Result := BigToStr(Bytes div 1048576) + ' MB'
  else
    Result := BigToStr(Bytes div 1024) + ' KB';
end;

procedure CurUnstepChanged(CurUnStep: TUninstallStep);
var
  Cmd, DataDir: String;
  Bytes: Int64;
  Ok: Boolean;
begin
  if CurUnStep <> usUninstall then
    Exit;
  Cmd := UpCase(ExpandConstant('{cmdline}'));
  if (Pos('/SILENT', Cmd) > 0) or (Pos('/VERYSILENT', Cmd) > 0) then
    Exit;
  DataDir := ExpandConstant('{localappdata}\CanOpener');
  if not DirExists(DataDir) then
    Exit;
  Bytes := DataDirSizeBytes(DataDir, Ok);
  if MsgBox('CanOpener''s data (the database, downloaded data and the startup error log) is stored separately from the program, in:' + #13#10#13#10
      + DataDir + #13#10#13#10
      + 'Its current size is ' + DataSizeText(Bytes) + '. Delete the data as well, so nothing is left behind?' + #13#10#13#10
      + 'Say No if you might reinstall CanOpener - the data will be kept, and a reinstall will use it.',
      mbConfirmation, MB_YESNO) = IDYES then
  begin
    if DelTree(DataDir) then
      MsgBox('CanOpener''s data has been deleted.', mbInformation, MB_OK)
    else
      MsgBox('Some of CanOpener''s data could not be deleted, probably because CanOpener is still running and holding its files. Close CanOpener, then delete the folder manually:' + #13#10#13#10
          + DataDir,
        mbInformation, MB_OK);
  end;
end;
