; Inno Setup 6 script for File Picker (PySide6 -OneFolder + LZMA2 solid compression).
; Compiled by package.ps1 into dist\FilePicker-Setup.exe.
;
; Override defaults from the command line with:
;   ISCC.exe /DAppVersion=2.2.1 /DSourceDir=..\dist\FilePicker /DOutputDir=..\dist gui\FilePicker.iss

#ifndef AppVersion
  #define AppVersion "2.2.1"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\FilePicker"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={{7B7E8F3E-3C2A-4D1B-9F7E-2A8D4C9E1B5F}
AppName=File Picker
AppVersion={#AppVersion}
AppVerName=File Picker {#AppVersion}
AppPublisher=File Picker
DefaultDirName={autopf}\File Picker
DefaultGroupName=File Picker
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=FilePicker-Setup
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\FilePicker.exe
UninstallDisplayName=File Picker
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\File Picker"; Filename: "{app}\FilePicker.exe"
Name: "{autodesktop}\File Picker"; Filename: "{app}\FilePicker.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\FilePicker.exe"; Description: "{cm:LaunchProgram,File Picker}"; Flags: nowait postinstall skipifsilent
