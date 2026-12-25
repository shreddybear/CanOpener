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
Filename: "{app}\webview2-bootstrapper.exe"; Parameters: "--silent --major-version-only --accept-license-terms"; Flags: waituntilterminated; Check: WebView2BootstrapperUsable
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
function WebView2BootstrapperUsable: Boolean;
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
