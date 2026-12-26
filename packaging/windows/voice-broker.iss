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
UninstallDisplayIcon={app}\program\voice-broker.ico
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
; Tall enough for the whole summary.
WizardSizePercent=130,150
SetupIconFile={#Files}\program\voice-broker.ico
WizardImageFile={#Files}\panel.png
WizardSmallImageFile={#Files}\small.png
; The same pictures in the dark, or Inno Setup shows its own there.
WizardImageFileDynamicDark={#Files}\panel.png
WizardSmallImageFileDynamicDark={#Files}\small.png

; PrepareToInstall has closed everything by then. This is the net below it.
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
SetupMutex=VoiceBrokerSetup-71B5396C
#ifdef Trial
Compression=zip/1
#else
Compression=lzma2/max
#endif
SolidCompression=yes
#ifdef Trial
OutputBaseFilename=trial-{#Trial}
#else
OutputBaseFilename=VoiceBroker-{#Version}-Setup
#endif
; SIGNING: once there is a certificate, SignTool= belongs here, and SignedUninstaller=yes.

[Messages]
SetupAppTitle=Voice Broker
UninstallAppTitle=Voice Broker
SetupWindowTitle=Install %1
UninstallAppFullTitle=Remove %1
WelcomeLabel1=Ask in a chat. Approve on your phone. It gets done here.
WelcomeLabel2=A chat such as Codex or Hermes can start and guide coding sessions on this computer, and Voice Broker asks you on your phone first.%n%nThis only puts the program here. You connect your phone afterwards, when you open it.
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

[Files]
; Everything goes into one folder, so that an update can set the old one aside whole and put it back whole.
Source: "{#Files}\program\*"; DestDir: "{app}\program"; Flags: recursesubdirs createallsubdirs ignoreversion
#ifdef FailHalfway
; Only for the trial: a file that isn't there stops the installation after everything above was copied.
Source: "{src}\not-there"; DestDir: "{app}\program"; Flags: external
#endif

[Icons]
; Removed in the code below, and only while they still are ours.
Name: "{userprograms}\{#Name}"; Filename: "{app}\program\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}\program"; IconFilename: "{app}\program\voice-broker.ico"; Comment: "Is it running, stop and start it, and its settings"; Flags: uninsneveruninstall; Check: MayPutIcon('{userprograms}')
Name: "{userdesktop}\{#Name}"; Filename: "{app}\program\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}\program"; IconFilename: "{app}\program\voice-broker.ico"; Comment: "Is it running, stop and start it, and its settings"; Flags: uninsneveruninstall; Tasks: desktopicon; Check: MayPutIcon('{userdesktop}')

[Run]
Filename: "{app}\program\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}\program"; Description: "Open Voice Broker now"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; Python writes its own quick copies beside the files.
Type: filesandordirs; Name: "{app}\program"

[Code]
const
  { What "voice-desktop quit" answers. }
  STOPPED = 10;
  WORKING = 11;
  STUCK = 12;
  RUN_KEY = 'Software\Microsoft\Windows\CurrentVersion\Run';
  UNINSTALL_KEY = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1';
  AGENT_WORKS = 'An agent is working right now, and this would cut it off.' + #13#10 + #13#10 +
    'Wait until it is done, or let your assistant interrupt it. Then try again. Nothing was changed.';
  CANNOT_LOOK = 'Windows does not say which programs are running, so an agent could be working right now.' + #13#10 + #13#10 +
    'Restart the computer, then try again. Nothing was changed.';

type
  TLook = (Nobody, AgentWorks, CannotTell);

var
  WasRunning, SetAside, Finished: Boolean;
#ifdef AgentLate
  Looks: Integer;
#endif

function Inside(Path, Folder: String): Boolean;
begin
  Result := Pos(Lowercase(AddBackslash(Folder)), Lowercase(Path)) = 1;
end;

function Part(Rest: String): String;
begin
  Result := ExpandConstant('{app}\program') + Rest;
end;

{ Our own Python processes: the broker, its settings page, the connections of assistants, and agents' turns.
  With Finish, all of them are ended. Whoever does that has made sure before that no agent works. }
function LookAtPrograms(Finish: Boolean): TLook;
var
  Locator, Service, Found, Item: Variant;
  Path, Line: String;
  I: Integer;
begin
  Result := Nobody;
  try
#ifdef NoLook
    RaiseException('only for the trial');
#endif
#ifdef AgentLate
    Looks := Looks + 1;                                    { only for the trial: an agent begins after the first look }
    if Looks > 1 then begin
      Result := AgentWorks;
      Exit;
    end;
#endif
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Found := Service.ExecQuery('SELECT * FROM Win32_Process WHERE Name="python.exe" OR Name="pythonw.exe"');
    for I := 0 to Found.Count - 1 do begin
      Item := Found.ItemIndex(I);
      if VarIsNull(Item.ExecutablePath) then Continue;     { somebody else's }
      Path := Item.ExecutablePath;
      if not Inside(Path, ExpandConstant('{app}')) then Continue;
      if VarIsNull(Item.CommandLine) then begin
        Result := CannotTell;
        Continue;
      end;
      Line := Item.CommandLine;
      if Pos('managed_sessions.py', Line) > 0 then begin
        Result := AgentWorks;
        Continue;                                          { never ended here, whatever was asked }
      end;
      if Finish then Item.Terminate(0);
    end;
  except
    Log('Could not look at the running programs: ' + GetExceptionMessage);
    Result := CannotTell;
  end;
end;

{ Stops the broker. Empty when the way is free, otherwise what to tell the person. }
function StopAll: String;
var
  Answer: Integer;
begin
  Result := '';
  case LookAtPrograms(False) of
    AgentWorks: Result := AGENT_WORKS;
    CannotTell: Result := CANNOT_LOOK;
  end;
  if Result <> '' then Exit;
  Answer := 0;
  if FileExists(Part('\python\python.exe')) then
    if not Exec(Part('\python\python.exe'), '-I -m voice_broker.desktop quit', Part(''), SW_HIDE, ewWaitUntilTerminated, Answer) then
      Answer := 0;
  Log('quit answered ' + IntToStr(Answer));
  WasRunning := Answer = STOPPED;
  if Answer = WORKING then
    Result := AGENT_WORKS
  else if Answer = STUCK then
    Result := 'Voice Broker is running and did not stop.' + #13#10 + #13#10 +
      'Open it, choose Stop Voice Broker, then try again. Nothing was changed.'
  else begin
    case LookAtPrograms(True) of
      AgentWorks: Result := AGENT_WORKS;
      CannotTell: Result := CANNOT_LOOK;
    end;
    Sleep(500);                                            { until Windows has let go of the files }
  end;
end;

procedure StartAgain;
var
  Code: Integer;
begin
  { It ran before, and somebody may count on it from their phone. }
  if WasRunning then
    Exec(Part('\python\pythonw.exe'), '-I -m voice_broker.desktop serve', Part(''), SW_HIDE, ewNoWait, Code);
  WasRunning := False;
end;

function IsEmpty(Folder: String): Boolean;
var
  Found: TFindRec;
begin
  Result := True;
  if FindFirst(AddBackslash(Folder) + '*', Found) then
    try
      repeat
        if (Found.Name <> '.') and (Found.Name <> '..') then Result := False;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
end;

{ A folder with something in it is only used if Windows knows it as our own installation. }
function IsOurs(Folder: String): Boolean;
var
  Known: String;
begin
  Result := RegQueryStringValue(HKCU, UNINSTALL_KEY, 'InstallLocation', Known) and
    (CompareText(RemoveBackslashUnlessRoot(Known), RemoveBackslashUnlessRoot(Folder)) = 0);
end;

{ Takes back what an update began: the old program is there again as it was.
  "program.before" is always a whole program. It only has this name while an update is unfinished. }
function PutBack: Boolean;
begin
  LookAtPrograms(True);
  if DirExists(Part('')) and not DelTree(Part(''), True, True, True) then
    Log('Could not remove the unfinished program');
  Result := RenameFile(Part('.before'), Part(''));
  if Result then
    Log('The old version is back')
  else
    Log('Could not put the old version back');
end;

{ What this returns is shown, and nothing is installed. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if DirExists(ExpandConstant('{app}')) and not IsEmpty(ExpandConstant('{app}')) and not IsOurs(ExpandConstant('{app}')) then begin
    Result := 'There are already other files in this folder:' + #13#10 + ExpandConstant('{app}') + #13#10 + #13#10 +
      'Move them somewhere else or choose another folder, then try again. Nothing was changed.';
    Exit;
  end;
  { Without a program of ours there is nothing that could run. }
  if DirExists(Part('')) or DirExists(Part('.before')) then Result := StopAll;
  if Result = '' then begin
    { Left over when the computer went off: the rest of an old version, or an update that never got to its end. }
    if DirExists(Part('.old')) then DelTree(Part('.old'), True, True, True);
    if DirExists(Part('.before')) then PutBack;
    if DirExists(Part('')) then begin
      SetAside := RenameFile(Part(''), Part('.before'));
      if not SetAside then
        Result := 'Another program is still using files of Voice Broker.' + #13#10 + #13#10 +
          'Close Codex, Hermes and other assistants, then try again. Nothing was changed.';
    end;
  end;
  if Result <> '' then StartAgain;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    Finished := True;
    { Its name goes first, in one step. A half deleted "program.before" could be taken for the way back. }
    if SetAside and RenameFile(Part('.before'), Part('.old')) then DelTree(Part('.old'), True, True, True);
    StartAgain;
  end;
end;

{ Always called at the end, also after an error or a cancel. }
procedure DeinitializeSetup;
begin
  if SetAside and not Finished then begin
    if PutBack then
      StartAgain
    else
      SuppressibleMsgBox('The update did not finish, and the old version could not be put back. Voice Broker does not work right now.' + #13#10 + #13#10 +
        'Your settings and records were not touched. Restart the computer, then run this installer again.', mbError, MB_OK, IDOK);
  end;
end;

{ Where an icon leads. Empty if there is none or it can't be read. }
function IconTarget(File: String): String;
var
  Shell, Link: Variant;
begin
  Result := '';
  if FileExists(File) then
    try
      Shell := CreateOleObject('WScript.Shell');
      Link := Shell.CreateShortcut(File);
      Result := Link.TargetPath;
    except
      Log('Could not read the icon: ' + GetExceptionMessage);
    end;
end;

{ Nothing of that name yet, or an icon of the installation from the source code. Never somebody else's. }
function MayPutIcon(Folder: String): Boolean;
var
  File: String;
begin
  File := ExpandConstant(Folder) + '\{#Name}.lnk';
  Result := not FileExists(File) or Inside(IconTarget(File), ExpandConstant('{localappdata}\VoiceBrokerRuntime'));
end;

procedure RemoveIcon(Folder: String);
var
  File: String;
begin
  File := ExpandConstant(Folder) + '\{#Name}.lnk';
  if Inside(IconTarget(File), ExpandConstant('{app}')) then DeleteFile(File);
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  Icons, Existing: String;
begin
  Icons := 'Start menu';
  if WizardIsTaskSelected('desktopicon') then Icons := 'Start menu and desktop';
  Existing := '';
  if FileExists(Part('\python\python.exe')) then
    Existing := 'There is already a version here' + NewLine + Space +
      'It is replaced. Your settings and records stay.' + NewLine + Space +
      'If it runs, it stops now and starts again afterwards. Open windows close.' + NewLine + Space +
      'Restart Codex, Hermes and other assistants that use it.' + NewLine + NewLine;
  Result := Existing + 'What' + NewLine + Space + '{#Name} {#Version}, a preview, with its own Python {#Python}' + NewLine + NewLine +
    'Where' + NewLine + Space + ExpandConstant('{app}') + NewLine + Space + 'About 75 MB, only for your user' + NewLine + NewLine +
    'Icons' + NewLine + Space + Icons + NewLine + NewLine +
    'Starts by itself' + NewLine + Space + 'No. You can switch that on later, in Voice Broker.' + NewLine + NewLine +
    'Goes online' + NewLine + Space + 'Not now. Later it contacts the ntfy server you enter.' + NewLine + NewLine +
    'Removing it' + NewLine + Space + 'Windows'' settings, Apps, Installed apps';
end;

function InitializeUninstall: Boolean;
var
  Trouble: String;
begin
  Trouble := '';
  case LookAtPrograms(False) of
    AgentWorks: Trouble := AGENT_WORKS;
    CannotTell: Trouble := CANNOT_LOOK;
  end;
  Result := Trouble = '';
  if not Result then SuppressibleMsgBox(Trouble, mbError, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Entry, Settings, Trouble: String;
  Code: Integer;
begin
  if CurUninstallStep = usUninstall then begin
    Trouble := StopAll;                                    { once more: an agent may have begun since the question }
    if Trouble <> '' then begin
      StartAgain;
      SuppressibleMsgBox(Trouble, mbError, MB_OK, IDOK);
      Abort;
    end;
    { Only our own start entry, which the settings page writes, and our own icons. }
    if RegQueryStringValue(HKCU, RUN_KEY, 'VoiceBroker', Entry) and
       (Pos(Lowercase('"' + ExpandConstant('{app}\')), Lowercase(Entry)) = 1) then
      RegDeleteValue(HKCU, RUN_KEY, 'VoiceBroker');
    RemoveIcon('{userprograms}');
    RemoveIcon('{userdesktop}');
    DelTree(Part('.before'), True, True, True);
    DelTree(Part('.old'), True, True, True);
  end;
  if CurUninstallStep = usDone then begin
    Settings := ExpandConstant('{localappdata}\VoiceBroker');
    if DirExists(Settings) and not UninstallSilent then
      if TaskDialogMsgBox('Your settings and records are still here', Settings + #13#10 + #13#10 +
                'The access token for your phone messages is in there, too. Keep the folder if you want to install Voice Broker again. ' +
                'Otherwise delete it yourself.', mbInformation, MB_YESNO, ['Open the folder', 'Leave it there'], 0) = IDYES then
        ShellExec('open', Settings, '', '', SW_SHOW, ewNoWait, Code);
  end;
end;
