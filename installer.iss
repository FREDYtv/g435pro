[Setup]
AppName=G435 Pro
AppVersion=1.1.0
DefaultDirName={autopf}\G435Pro
DefaultGroupName=G435 Pro
OutputBaseFilename=G435Pro-Setup
SetupIconFile=assets\g435pro.ico
UninstallDisplayIcon={app}\G435Pro.exe
PrivilegesRequired=lowest
[Files]
Source: "dist\G435Pro\*"; DestDir: "{app}"; Flags: recursesubdirs
[Icons]
Name: "{group}\G435 Pro"; Filename: "{app}\G435Pro.exe"
[Run]
Filename: "{app}\G435Pro.exe"; Parameters: "--install-shutdown-task"; Flags: runhidden; StatusMsg: "Задача выключения наушников..."
Filename: "{app}\G435Pro.exe"; Flags: nowait postinstall skipifsilent
[UninstallRun]
Filename: "{app}\G435Pro.exe"; Parameters: "--remove-shutdown-task"; Flags: runhidden
