#define AppVersion "1.0.0rc1"
#define NumericVersion "1.0.0.1"
#ifndef SourceDir
  #define SourceDir "..\release-output\NoxFlow-1.0.0rc1-windows-x64"
#endif
#ifndef ArtifactDir
  #define ArtifactDir "..\release-output"
#endif

[Setup]
AppId={{5D111DC6-5D4D-4EEC-A5B7-49E90A741A07}
AppName=NoxFlow
AppVersion={#AppVersion}
VersionInfoVersion={#NumericVersion}
VersionInfoProductVersion={#NumericVersion}
DefaultDirName={localappdata}\Programs\NoxFlow
DefaultGroupName=NoxFlow
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#ArtifactDir}
OutputBaseFilename=NoxFlow-Setup-{#AppVersion}-windows-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes
CloseApplications=yes
RestartApplications=no
UninstallDisplayName=NoxFlow {#AppVersion}
UninstallDisplayIcon={app}\NoxFlow.exe
SetupIconFile=icon.ico
LicenseFile={#SourceDir}\LICENSE

; Remove only files managed by the application before an in-place reinstall.
; User data is stored outside {app} and is intentionally preserved.
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\licenses"
Type: files; Name: "{app}\NoxFlow.exe"
Type: files; Name: "{app}\README.txt"
Type: files; Name: "{app}\LICENSE"
Type: files; Name: "{app}\THIRD_PARTY_NOTICES.md"
Type: files; Name: "{app}\VERSION.txt"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\NoxFlow"; Filename: "{app}\NoxFlow.exe"
Name: "{autodesktop}\NoxFlow"; Filename: "{app}\NoxFlow.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Criar um atalho na área de trabalho"; GroupDescription: "Atalhos adicionais:"

[Run]
Filename: "{app}\NoxFlow.exe"; Description: "Abrir NoxFlow"; Flags: nowait postinstall skipifsilent

; User data lives under Qt's per-user data/config/cache locations. It is
; deliberately not listed in [UninstallDelete], so uninstall/reinstall preserves it.
