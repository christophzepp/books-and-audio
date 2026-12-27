; Adapted from Cleanuparr installers/windows/cleanuparr-installer.iss, GPL-3.0.
; Compile the generated copy inside the output directory using Inno Setup 6.
#define MyAppName "Books & Audio"
#define MyAppVersion "@VERSION@"
#define MyAppURL "https://github.com/christophzepp/books-and-audio"
[Setup]
AppId={{81A3E5F8-60E4-48B2-9C3A-05609468036B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisherURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\BooksAndAudio
DefaultGroupName=Books and Audio
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=installer
OutputBaseFilename=BooksAudio-{#MyAppVersion}-Setup
Compression=lzma
SolidCompression=yes
WizardStyle=modern
RestartApplications=no
[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
[Files]
Source: "books-audio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\Books and Audio"; Filename: "{app}\packaging\Start.cmd"
Name: "{userdesktop}\Books and Audio"; Filename: "{app}\packaging\Start.cmd"; Tasks: desktopicon
[Run]
Filename: "{app}\packaging\Start.cmd"; Description: "Books and Audio mit Docker Desktop starten"; Flags: postinstall unchecked shellexec nowait skipifsilent
