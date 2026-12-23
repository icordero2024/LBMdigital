; Inno Setup (https://jrsoftware.org/isinfo.php). Compilar despues de build.bat
[Setup]
AppName=LBM digital
AppVersion=1.0
DefaultDirName={autopf}\LBM digital
DefaultGroupName=LBM digital
OutputDir=..\dist
OutputBaseFilename=Instalar-LBM-digital
Compression=lzma
SolidCompression=yes
PrivilegesRequired=lowest
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Files]
Source: "..\dist\LBM digital\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autodesktop}\LBM digital"; Filename: "{app}\LBM digital.exe"
Name: "{group}\LBM digital"; Filename: "{app}\LBM digital.exe"

[Run]
Filename: "{app}\LBM digital.exe"; Description: "Abrir LBM digital"; Flags: nowait postinstall skipifsilent
