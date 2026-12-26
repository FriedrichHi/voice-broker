; The Windows installer. build.py collects the files and calls this with Version, WindowsVersion, Python and Files.
; It only puts the program there: the guided setup is Voice Broker's own first start, because installers that come
; through winget or a store run without showing anything.
#define Name "Voice Broker"
#define Home "https://github.com/FriedrichHi/voice-broker"

[Setup]
; Windows and winget know the program by this. It never changes.
AppId={{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}
AppName={#Name}
AppVersion={#WindowsVersion}
AppVerName={#Name} {#Version}
VersionInfoVersion={#WindowsVersion}
UninstallDisplayName={#Name}
UninstallDisplayIcon={app}\voice-broker.ico
AppPublisher=Friedrich Hirler
AppPublisherURL={#Home}
AppSupportURL={#Home}/issues
AppUpdatesURL={#Home}/releases

; For this user only, never with administrator rights.
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\{#Name}
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

DisableWelcomePage=no
DisableDirPage=yes
DisableProgramGroupPage=yes
WizardStyle=modern dynamic
SetupIconFile={#Files}\program\voice-broker.ico
WizardImageFile={#Files}\panel.png
WizardSmallImageFile={#Files}\small.png

; PrepareToInstall has closed everything by then. This is the net below it.
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
Compression=lzma2/max
SolidCompression=yes
OutputBaseFilename=VoiceBroker-{#Version}-Setup
; SIGNING: once there is a certificate, SignTool= belongs here, and SignedUninstaller=yes.

[Messages]
SetupWindowTitle=Install %1
UninstallAppFullTitle=Remove %1
WelcomeLabel1=An assistant that works here, and a phone that decides
WelcomeLabel2=Voice Broker lets an AI assistant start and guide coding sessions on this computer, and asks you on your phone first.%n%nThis only puts the program here. You connect your phone afterwards, when you open it.
WizardSelectTasks=Icons
SelectTasksDesc=Where do you want to open Voice Broker from?
SelectTasksLabel2=It is always in the Start menu.
WizardReady=Summary
ClickNext=Nothing is changed until you choose Install.
ReadyLabel1=Nothing has been changed yet.
ReadyLabel2a=Choose Install to go ahead, or Back to change something.
ReadyLabel2b=Choose Install to go ahead.
WizardPreparing=Getting ready
PreparingDesc=Looking for a Voice Broker that is running.
WizardInstalling=Installing
InstallingLabel=Copying the files. Nothing is downloaded.
FinishedHeadingLabel=Voice Broker is installed
FinishedLabel=You find it in the Start menu. The first time you open it, it leads you through the setup.
FinishedLabelNoIcons=You find it in the Start menu. The first time you open it, it leads you through the setup.
ClickFinish=
ConfirmUninstall=Remove %1 from this computer?%n%nIt is stopped first. Your settings and records stay.
UninstallStatusLabel=Removing the program, its icons and its start entry.
UninstalledAll=%1 is removed.

[Tasks]
Name: desktopicon; Description: "Also put an icon on the desktop"; Flags: unchecked

[InstallDelete]
; An older version leaves nothing behind that the new one could pick up. Settings are never in here.
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#Files}\program\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{userprograms}\{#Name}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}"; IconFilename: "{app}\voice-broker.ico"; Comment: "Is it running, stop and start it, and its settings"; Check: Free('{userprograms}')
Name: "{userdesktop}\{#Name}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}"; IconFilename: "{app}\voice-broker.ico"; Comment: "Is it running, stop and start it, and its settings"; Tasks: desktopicon; Check: Free('{userdesktop}')

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}"; Description: "Open Voice Broker now"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; Python writes its own quick copies beside the files.
Type: filesandordirs; Name: "{app}\python"

[Code]
const
  { What "voice-desktop quit" answers. }
  STOPPED = 10;
  WORKING = 11;
  STUCK = 12;
  RUN_KEY = 'Software\Microsoft\Windows\CurrentVersion\Run';
  AGENT_WORKS = 'An agent is working right now, and this would cut it off.' + #13#10 + #13#10 +
    'Wait until it is done, or let your assistant interrupt it. Then try again. Nothing was changed.';

var
  WasRunning: Boolean;

{ Our own Python processes: the broker, its settings page, and the connections of assistants.
  True if one of them is an agent's turn. With Finish, all of them are ended. }
function LookAtPrograms(Finish: Boolean): Boolean;
var
  Locator, Service, Found, Item: Variant;
  Path, Line: String;
  I: Integer;
begin
  Result := False;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Found := Service.ExecQuery('SELECT * FROM Win32_Process WHERE Name="python.exe" OR Name="pythonw.exe"');
    for I := 0 to Found.Count - 1 do begin
      Item := Found.ItemIndex(I);
      if VarIsNull(Item.ExecutablePath) then Continue;
      Path := Item.ExecutablePath;
      if Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(Path)) <> 1 then Continue;
      Line := '';
      if not VarIsNull(Item.CommandLine) then Line := Item.CommandLine;
      if Pos('managed_sessions.py', Line) > 0 then Result := True;
      if Finish then Item.Terminate(0);
    end;
  except
    Log('Could not look at the running programs: ' + GetExceptionMessage);
  end;
end;

function AskToStop: Integer;
var
  Python: String;
begin
  Result := 0;
  Python := ExpandConstant('{app}\python\python.exe');
  if FileExists(Python) then
    if not Exec(Python, '-I -m voice_broker.desktop quit', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Result) then
      Result := 0;
  Log('quit answered ' + IntToStr(Result));
end;

{ Before a newer version goes over the old one. What this returns is shown, and nothing is installed. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Answer: Integer;
begin
  Result := '';
  if LookAtPrograms(False) then
    Answer := WORKING
  else
    Answer := AskToStop;
  WasRunning := Answer = STOPPED;
  if Answer = WORKING then
    Result := AGENT_WORKS
  else if Answer = STUCK then
    Result := 'Voice Broker is running and did not stop.' + #13#10 + #13#10 +
      'Open it, choose Stop Voice Broker, then try again. Nothing was changed.'
  else
    LookAtPrograms(True);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Code: Integer;
begin
  { It ran before the update, and somebody may count on it from their phone. }
  if (CurStep = ssPostInstall) and WasRunning then
    Exec(ExpandConstant('{app}\python\pythonw.exe'), '-I -m voice_broker.desktop serve', ExpandConstant('{app}'), SW_HIDE, ewNoWait, Code);
end;

{ Whether an icon may go there: nothing of that name yet, or one of ours. }
function Free(Folder: String): Boolean;
var
  File, Target: String;
  Shell, Link: Variant;
begin
  File := ExpandConstant(Folder) + '\{#Name}.lnk';
  Result := not FileExists(File);
  if not Result then
    try
      Shell := CreateOleObject('WScript.Shell');
      Link := Shell.CreateShortcut(File);
      Target := Link.TargetPath;
      Target := Lowercase(Target);
      Result := (Pos(Lowercase(ExpandConstant('{app}\')), Target) = 1) or
        (Pos(Lowercase(ExpandConstant('{localappdata}\VoiceBrokerRuntime\')), Target) = 1);
    except
      Log('Could not read the icon: ' + GetExceptionMessage);
    end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  Icons, Existing: String;
begin
  Icons := 'Start menu';
  if WizardIsTaskSelected('desktopicon') then Icons := 'Start menu and desktop';
  Existing := '';
  if FileExists(ExpandConstant('{app}\python\python.exe')) then
    Existing := NewLine + NewLine + 'There is already a version here' + NewLine + Space +
      'It is replaced. Your settings and records stay.' + NewLine + Space +
      'If it is running, it stops now and starts again afterwards. Open windows close.' + NewLine + Space +
      'Restart Codex, Hermes and other assistants that use it.';
  Result := 'What' + NewLine + Space + '{#Name} {#Version}, with its own Python {#Python}' + NewLine + NewLine +
    'Where' + NewLine + Space + ExpandConstant('{app}') + NewLine + Space + 'About 75 MB, only for your user' + NewLine + NewLine +
    'Icons' + NewLine + Space + Icons + NewLine + NewLine +
    'Starts by itself' + NewLine + Space + 'No. You can switch that on later, in Voice Broker.' + NewLine + NewLine +
    'Goes online' + NewLine + Space + 'Not now. Later it contacts the ntfy server you enter.' + NewLine + NewLine +
    'Removing it' + NewLine + Space + 'Windows'' settings, Apps, Installed apps' + Existing;
end;

function InitializeUninstall: Boolean;
begin
  Result := not LookAtPrograms(False);
  if not Result then
    SuppressibleMsgBox(AGENT_WORKS, mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Entry, Settings: String;
  Code: Integer;
begin
  if CurUninstallStep = usUninstall then begin
    AskToStop;
    LookAtPrograms(True);
    { Only our own start entry, which the settings page writes. }
    if RegQueryStringValue(HKCU, RUN_KEY, 'VoiceBroker', Entry) and
       (Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(Entry)) > 0) then
      RegDeleteValue(HKCU, RUN_KEY, 'VoiceBroker');
  end;
  if CurUninstallStep = usDone then begin
    Settings := ExpandConstant('{localappdata}\VoiceBroker');
    if DirExists(Settings) and not UninstallSilent then
      if MsgBox('Your settings and records are still here, with the access token for your phone messages:' + #13#10 + #13#10 +
                Settings + #13#10 + #13#10 + 'Keep the folder if you want to install Voice Broker again. Otherwise delete it yourself.' + #13#10 + #13#10 +
                'Open the folder now?', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        ShellExec('open', Settings, '', '', SW_SHOW, ewNoWait, Code);
  end;
end;
