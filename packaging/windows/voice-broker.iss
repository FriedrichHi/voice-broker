; The Windows installer. build.py collects the files and calls this with Version, WindowsVersion, Python, Files and Manifest.
; It only puts the program there: the guided setup is Voice Broker's own first start, because installers that come
; through winget or a store run without showing anything.
#ifndef Manifest
  #error build.py calls this with the checksum of files.txt
#endif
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

; What may be closed is decided in the code below, and nothing else closes anything.
CloseApplications=no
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
SelectTasksLabel2=It gets one in the Start menu, unless there is already something else with this name.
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
; Copied beside the program that is there. Only when all of it is in place, the two change names.
Source: "{#Files}\program\*"; DestDir: "{app}\program.new"; Flags: recursesubdirs createallsubdirs ignoreversion
; The one that checks. A damaged installation can't be trusted to check itself.
Source: "{#Files}\program\check.py"; Flags: dontcopy
#ifdef FailHalfway
; Only for the trial: a file that isn't there stops the installation after everything above was copied.
Source: "{src}\not-there"; DestDir: "{app}\program.new"; Flags: external
#endif

[Icons]
; Removed in the code below, and only while they still are ours.
Name: "{userprograms}\{#Name}"; Filename: "{app}\program\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}"; IconFilename: "{app}\program\voice-broker.ico"; Comment: "Is it running, stop and start it, and its settings"; Flags: uninsneveruninstall; Check: MayPutIcon('{userprograms}')
Name: "{userdesktop}\{#Name}"; Filename: "{app}\program\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop open"; WorkingDir: "{app}"; IconFilename: "{app}\program\voice-broker.ico"; Comment: "Is it running, stop and start it, and its settings"; Flags: uninsneveruninstall; Tasks: desktopicon; Check: MayPutIcon('{userdesktop}')

[Run]
Filename: "{app}\program\python\pythonw.exe"; Parameters: "-I -m voice_broker.desktop --after-setup open"; WorkingDir: "{app}"; Description: "Open Voice Broker now"; Flags: postinstall nowait skipifsilent

[InstallDelete]
; What Inno Setup leaves when it is cut off while it copies itself.
Type: files; Name: "{app}\is-*.tmp"

[UninstallDelete]
Type: files; Name: "{app}\is-*.tmp"
; The installer's own list names the folder that everything was copied to at first.
Type: filesandordirs; Name: "{app}\program"
Type: filesandordirs; Name: "{app}\program.new"
Type: filesandordirs; Name: "{app}\program.old"
Type: filesandordirs; Name: "{app}\program.gone"

[Code]
#if VER < EncodeVer(6,7,0)
  #error Inno Setup 6.7 or newer is needed.
#endif
const
  { What "voice-desktop quit" answers. Every other number means that it couldn't tell. }
  STOPPED = 10;
  WORKING = 11;
  STUCK = 12;
  STOPPED_BUT_WORKING = 13;
  STILL_STOPPING = 14;
  { The program doesn't start while this is there, see desktop.py. }
  MUTEX = 'VoiceBrokerSetup-71B5396C';
  NOT_FINISHED = 9;
  START = '-I -m voice_broker.desktop ';
  RUN_KEY = 'Software\Microsoft\Windows\CurrentVersion\Run';
  UNINSTALL_KEY = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1';
  AGENT_WORKS = 'An agent is working right now, and this would cut it off.' + #13#10 + #13#10 +
    'Wait until it is done, or let your assistant interrupt it. Then try again. Nothing was changed.';
  NOT_BACK = 'Windows did not give the folder of Voice Broker its name back.' + #13#10 + #13#10 +
    'Restart the computer, then run this installer again. If Voice Broker ran before, open it afterwards and start it. ' +
    'Your settings and records were not touched.';
  UNCLEAR = 'Voice Broker could not say whether something of it is running.' + #13#10 + #13#10 +
    'Open it: it says what is wrong, often with its settings folder. Then try again. Nothing was changed.';
  IN_USE = 'Something of Voice Broker is still running: an agent, a Voice Broker with other settings, or a connected assistant.' + #13#10 + #13#10 +
    'Let agents finish, close Codex, Hermes and other assistants, then try again. The program was not changed.';

var
  WasRunning, Finished, FirstTime: Boolean;
  KnownVersion: String;
  ExitCode: Integer;

function Part(Rest: String): String;
begin
  Result := ExpandConstant('{app}\program') + Rest;
end;

function Command(Rest: String): String;
begin
  Result := '"' + Part('\python\pythonw.exe') + '" ' + START + Rest;
end;

{ -- what runs ------------------------------------------------------------------------------------
  The proof that nothing of ours runs is in two steps, see MoveAside: the program's folder gets another name, so
  nothing new can start from it, and then its Python has to be free. Windows renames the folder of a running
  program without a word, but doesn't let anybody write into the program's file. What follows only makes the
  way there friendlier. }

function EndsWith(Text, Ending: String): Boolean;
begin
  Result := (Length(Text) >= Length(Ending)) and (Copy(Text, Length(Text) - Length(Ending) + 1, Length(Ending)) = Ending);
end;

{ Looks at the programs that run with our Python. An assistant's connection and a settings page keep nothing that
  could get lost. With Finish they are ended. Anything else is never touched, and named in the answer. }
function Running(Finish: Boolean): String;
var
  Locator, Service, Found, Item: Variant;
  Path, Line: String;
  I: Integer;
begin
  Result := '';
  try
#ifdef Blind
    RaiseException('only for the trial');
#endif
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Found := Service.ExecQuery('SELECT * FROM Win32_Process WHERE Name="python.exe" OR Name="pythonw.exe"');
    for I := 0 to Found.Count - 1 do begin
      Item := Found.ItemIndex(I);
      if VarIsNull(Item.ExecutablePath) or VarIsNull(Item.CommandLine) then Continue;
      Path := Item.ExecutablePath;
      if (CompareText(Path, Part('\python\python.exe')) <> 0) and (CompareText(Path, Part('\python\pythonw.exe')) <> 0) then Continue;
      Line := Item.CommandLine;
      Line := Trim(Line);
      if (Pos(START, Line) > 0) and (EndsWith(Line, ' mcp') or EndsWith(Line, ' open') or EndsWith(Line, ' settings')) then begin
        if Finish then Item.Terminate(0);
      end else if Pos('managed_sessions.py', Line) > 0 then
        Result := AGENT_WORKS
      else if Result = '' then
        Result := IN_USE;
    end;
  except
    Log('Could not look at the running programs: ' + GetExceptionMessage);
  end;
end;

function RenameSoon(Before, After: String): Boolean;
var
  I: Integer;
begin
  Result := False;
#ifdef Stays
  { Only for the trial: what was moved aside doesn't get its name back. }
  if (Before <> Part('.new')) and (After = Part('')) then Exit;
#endif
  for I := 1 to 16 do begin
    Result := RenameFile(Before, After);
    if Result then Exit;
    Sleep(500);
  end;
end;

{ The programs and libraries of the Python in this folder, programs first. False if the folder can't be read. }
function Runtime(Folder: String; Names: TStringList): Boolean;
var
  Found: TFindRec;
  Pass: Integer;
  Name: String;
begin
  Result := True;
  if not DirExists(Folder + '\python') then Exit;
  for Pass := 1 to 2 do begin
    { Every folder has "." and "..", so finding nothing means that it can't be read. }
    if not FindFirst(Folder + '\python\*', Found) then begin
      Result := False;
      Exit;
    end;
    try
      repeat
        Name := Lowercase(Found.Name);
        if (Found.Attributes and FILE_ATTRIBUTE_DIRECTORY = 0) and (Pos('python', Name) = 1) and
           (((Pass = 1) and EndsWith(Name, '.exe')) or ((Pass = 2) and EndsWith(Name, '.dll'))) then
          Names.Add(Folder + '\python\' + Found.Name);
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
  end;
end;

{ Whether no program runs with the Python in this folder. Nothing is written: Windows refuses already to open the
  file of a running program for that. A virus scanner may hold one for a moment, so it is asked for a while. }
function Unused(Folder: String): Boolean;
var
  Names: TStringList;
  Stream: TFileStream;
  I, J: Integer;
begin
  Result := False;
  Names := TStringList.Create;
  try
    if not Runtime(Folder, Names) then Exit;
    for J := 1 to 16 do begin
      Result := True;
      for I := 0 to Names.Count - 1 do
        try
          Stream := TFileStream.Create(Names[I], fmOpenReadWrite or fmShareExclusive);
          Stream.Free;
        except
          Result := False;
          if J = 16 then Log('In use: ' + Names[I] + ', ' + GetExceptionMessage);
        end;
      if Result then Exit;
      Sleep(500);
    end;
  finally
    Names.Free;
  end;
end;

{ Deletes a program for good. Its Python goes first, piece by piece: Windows doesn't delete the file of a running
  program, so one that has begun in the last moment stops this, and what was deleted before that comes back. }
function Discard(Folder: String): Boolean;
var
  Names: TStringList;
  I, J: Integer;
begin
  Result := True;
  if not DirExists(Folder) then Exit;
  Names := TStringList.Create;
  try
    Result := Runtime(Folder, Names);
    for I := 0 to Names.Count - 1 do
      if Result then Result := CopyFile(Names[I], Names[I] + '.keep', False);
    for I := 0 to Names.Count - 1 do
      if Result and not DeleteFile(Names[I]) then begin
        Log('Still in use, so it stays: ' + Names[I]);
        Result := False;
      end;
    if not Result then
      for J := 0 to Names.Count - 1 do
        if FileExists(Names[J]) then
          DeleteFile(Names[J] + '.keep')
        else if not RenameFile(Names[J] + '.keep', Names[J]) then
          Log('Could not put back ' + Names[J]);
  finally
    Names.Free;
  end;
  for I := 1 to 10 do
    if Result and DirExists(Folder) and not DelTree(Folder, True, True, True) then Sleep(500);
  if Result and DirExists(Folder) then begin
    Log('Some files are left in ' + Folder);
    Result := False;
  end;
end;

{ Whether the program in its place can load its parts. }
function Imports: Boolean;
var
  Code: Integer;
begin
  Result := Exec(Part('\python\python.exe'), '-I -c "import voice_broker.server, voice_broker.dashboard, voice_broker.mcp_adapter"',
    ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
  if not Result then Log('The program does not load');
end;

{ Also what is only used later has to be there, and be what was packed. With the checksum of the list: exactly the
  program this installer brings. }
function Complete(Checksum: String): Boolean;
var
  Code: Integer;
begin
  Result := Exec(Part('\python\python.exe'), Trim('-I "' + ExpandConstant('{tmp}\check.py') + '" "' + Part('') + '" ' + Checksum), ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
  if not Result then Log('Files of the program are missing or damaged');
end;

{ Gives the program's folder another name, but only keeps it that way if nothing runs in it. The look before it proves
  nothing, because something may start right after it. It spares a program that runs being without its folder. }
function MoveAside(Name: String): Boolean;
begin
  Result := Unused(Part('')) and RenameSoon(Part(''), Part(Name));
  if Result and not Unused(Part(Name)) then begin
    RenameSoon(Part(Name), Part(''));
    Result := False;
  end;
end;

{ What a power cut can leave: no program in its place, or two. Then the good one gets the place. Empty if all is well.
  The broker has to be stopped before. }
function Repair: String;
begin
  Result := '';
  { It went off while it was being removed, and somebody wants it again. }
  if not DirExists(Part('')) and not DirExists(Part('.old')) and DirExists(Part('.gone')) then
    if not RenameSoon(Part('.gone'), Part('')) then Result := NOT_BACK;
  if not DirExists(Part('.old')) then Exit;
  if DirExists(Part('')) then begin
    if Imports and Complete('') then begin
      { Only cleaning up was left to do. }
      if not Discard(Part('.old')) then Result := IN_USE;
      Exit;
    end;
    Log('The program in its place is damaged, the one from before comes back');
    if not (Unused(Part('')) and Discard(Part('.new')) and RenameSoon(Part(''), Part('.new'))) then begin
      Result := IN_USE;
      Exit;
    end;
  end;
  if not RenameSoon(Part('.old'), Part('')) then Result := NOT_BACK;
end;

{ Stops the broker. Empty when the way is free, otherwise what to tell the person. An answer nobody knows is no yes
  to an update: the broker might not be started again afterwards. }
function StopAll(Updating: Boolean): String;
var
  Answer: Integer;
begin
  Result := '';
  if not FileExists(Part('\python\python.exe')) then Exit;
  if not Exec(Part('\python\python.exe'), START + 'quit', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Answer) then
    Answer := -1;
  Log('quit answered ' + IntToStr(Answer));
  { Also one that ends a little later: it doesn't come back by itself. }
  WasRunning := (Answer = STOPPED) or (Answer = STOPPED_BUT_WORKING) or (Answer = STILL_STOPPING);
#ifdef Blind
  Answer := -1;
#endif
#ifdef Stays
  WasRunning := True;
#endif
  if (Answer = WORKING) or (Answer = STOPPED_BUT_WORKING) then
    Result := AGENT_WORKS
  else if Answer = STILL_STOPPING then
    Result := 'Voice Broker is still finishing something, so it did not stop in time.' + #13#10 + #13#10 +
      'Wait a minute, then try again. The program was not changed.'
  else if Answer = STUCK then
    Result := 'Voice Broker is running and did not stop, or somebody is still setting it up in a terminal.' + #13#10 + #13#10 +
      'Finish that, or open it and choose Stop Voice Broker. Then try again. The program was not changed.'
#ifndef Blind
  else if Updating and (Answer <> 0) and (Answer <> STOPPED) and Imports then
    Result := UNCLEAR
#endif
  ;
  if Result = '' then Result := Running(False);
  if Result = '' then Running(True);
end;

{ It ran before, and somebody may count on it from their phone. False if it should answer again and doesn't. }
function StartAgain: Boolean;
var
  Code, I: Integer;
begin
  Result := not WasRunning;
  if Result then Exit;
  WasRunning := False;
  { Without its folder there is nothing to start and nothing to open. The person has been told that already. }
  Result := not DirExists(Part(''));
  if Result then Exit;
  if not Exec(Part('\python\pythonw.exe'), START + '--after-setup serve', ExpandConstant('{app}'), SW_HIDE, ewNoWait, Code) then Exit;
  for I := 1 to 20 do begin
    Sleep(1000);
    Result := Exec(Part('\python\python.exe'), START + '--after-setup doctor', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
    if Result then Exit;
  end;
  Log('It did not start again');
end;

{ -- icons ----------------------------------------------------------------------------------------- }

{ Whether an icon starts Voice Broker's page and nothing else, from this installation or the one from the source code. }
function IconIs(File, Python: String): Boolean;
var
  Shell, Link: Variant;
  Target, Arguments: String;
begin
  Result := False;
  if FileExists(File) then
    try
      Shell := CreateOleObject('WScript.Shell');
      Link := Shell.CreateShortcut(File);
      Target := Link.TargetPath;
      Arguments := Link.Arguments;
      Result := (CompareText(Target, Python) = 0) and (Arguments = START + 'open');
    except
      Log('Could not read the icon: ' + GetExceptionMessage);
    end;
end;

function MayPutIcon(Folder: String): Boolean;
var
  File: String;
begin
  File := ExpandConstant(Folder) + '\{#Name}.lnk';
  Result := not FileExists(File) or IconIs(File, ExpandConstant('{localappdata}\VoiceBrokerRuntime\Scripts\pythonw.exe'));
end;

procedure RemoveIcon(Folder: String);
var
  File: String;
begin
  File := ExpandConstant(Folder) + '\{#Name}.lnk';
  if IconIs(File, Part('\python\pythonw.exe')) then DeleteFile(File);
end;

{ -- installing and updating ---------------------------------------------------------------------- }

function IsEmpty(Folder: String): Boolean;
var
  Found: TFindRec;
begin
  { Every folder has "." and "..". If not even these are found, it can't be read. }
  Result := FindFirst(AddBackslash(Folder) + '*', Found);
  if Result then
    try
      repeat
        if (Found.Name <> '.') and (Found.Name <> '..') then Result := False;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
end;

{ A plain file with the name of one of our folders. No folder can take its place, and it isn't ours to delete. }
function FileInTheWay: String;
var
  Names: TArrayOfString;
  I: Integer;
begin
  Result := '';
  SetArrayLength(Names, 3);
  Names[0] := ''; Names[1] := '.new'; Names[2] := '.old';
  for I := 0 to 2 do
    if FileExists(Part(Names[I])) then
      Result := 'There is a file where Voice Broker needs a folder:' + #13#10 + Part(Names[I]) + #13#10 + #13#10 +
        'Move it somewhere else, then try again. Nothing was changed.';
end;

{ A folder with something in it is only used if Windows knows it as our own installation. }
function FolderTrouble: String;
var
  Folder, Known: String;
  Old, New: Int64;
begin
  Result := '';
  Folder := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if RegQueryStringValue(HKCU, UNINSTALL_KEY, 'InstallLocation', Known) then
    Known := RemoveBackslashUnlessRoot(Known);
  if (Known <> '') and DirExists(Known) then begin
    if CompareText(Known, Folder) <> 0 then
      Result := 'Voice Broker is already installed in another folder:' + #13#10 + Known + #13#10 + #13#10 +
        'Install it there, or remove it first under Windows'' settings, Apps, Installed apps. Nothing was changed.'
    else if RegQueryStringValue(HKCU, UNINSTALL_KEY, 'DisplayVersion', KnownVersion) and StrToVersion(KnownVersion, Old) and
            StrToVersion('{#WindowsVersion}', New) and (ComparePackedVersion(Old, New) > 0) then
      Result := 'A newer version is already installed: ' + KnownVersion + #13#10 + #13#10 +
        'If you want the older one, remove the newer one first. Nothing was changed.';
  end else if DirExists(Folder) and not IsEmpty(Folder) then
    Result := 'There are already other files in this folder:' + #13#10 + Folder + #13#10 + #13#10 +
      'Move them somewhere else or choose another folder, then try again. Nothing was changed.';
end;

{ What this returns is shown, and nothing is installed. }
function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := FolderTrouble;
  if Result = '' then Result := FileInTheWay;
  if Result <> '' then Exit;
  { Now, because a full disk would show here, and nothing has been stopped yet. }
  ExtractTemporaryFile('check.py');
  { Without a program in its place there is nothing to ask. }
  if not DirExists(Part('')) then Result := Repair;
  if Result = '' then Result := StopAll(True);
  if Result = '' then Result := Repair;
  if (Result = '') and DirExists(Part('')) then begin
    { There and back: the proof that nothing runs, before anything is copied. }
    if not MoveAside('.old') then
      Result := IN_USE
    else
      RenameSoon(Part('.old'), Part(''));
    if not DirExists(Part('')) then
      Result := NOT_BACK;
  end;
  if (Result = '') and not (Discard(Part('.new')) and Discard(Part('.gone'))) then
    Result := IN_USE;
  if (Result <> '') and not StartAgain then
    Result := Result + #13#10 + #13#10 + 'It was stopped for this and did not start again. Open it to see why.';
end;

{ Whether the new program is all there and works. }
function Loads: Boolean;
begin
#ifdef Broken
  DeleteFile(Part('\python\Lib\site-packages\voice_broker\server.py'));
#endif
  Result := Imports and Complete('{#Manifest}');
end;

{ The new program takes the place of the old one. False if everything is as it was before. }
function ChangeOver: Boolean;
var
  Old, Free: Boolean;
begin
  Result := False;
  Old := DirExists(Part(''));
  Free := True;
  if Old then begin
    Running(True);                                         { an assistant may have connected again }
    Free := MoveAside('.old');
    if not Free and DirExists(Part('')) then Exit;
  end;
  Result := Free and RenameSoon(Part('.new'), Part('')) and Loads;
  if Result or not Old then Exit;
  if DirExists(Part('')) then RenameSoon(Part(''), Part('.new'));
  if DirExists(Part('.new')) and not DirExists(Part('')) then RenameSoon(Part('.old'), Part(''));
end;

function IconsLeft: Boolean;
begin
  Result := IconIs(ExpandConstant('{userprograms}\{#Name}.lnk'), Part('\python\pythonw.exe')) or
    IconIs(ExpandConstant('{userdesktop}\{#Name}.lnk'), Part('\python\pythonw.exe'));
end;

{ Whether anything of a first installation is still there. }
function Left: Boolean;
begin
  Result := DirExists(Part('')) or DirExists(Part('.new')) or IconsLeft or
    FileExists(ExpandConstant('{app}\unins000.exe')) or FileExists(ExpandConstant('{app}\unins000.dat'));
end;

{ A first installation that didn't work leaves nothing that could be opened. The remover goes last, so that Windows
  can still remove what couldn't be deleted here. }
procedure TakeBack;
var
  I: Integer;
  Gone: Boolean;
begin
  Log('Taking the first installation back');
  Gone := Discard(Part('')) and Discard(Part('.new'));
  for I := 1 to 10 do begin
    RemoveIcon('{userprograms}');
    RemoveIcon('{userdesktop}');
    if Gone and not IconsLeft and
       (DeleteFile(ExpandConstant('{app}\unins000.exe')) or not FileExists(ExpandConstant('{app}\unins000.exe'))) then
      DeleteFile(ExpandConstant('{app}\unins000.dat'));
    if not Left then break;
    Sleep(500);
  end;
  { Windows must not list something that isn't there. While something is left, the entry stays: with it, this installer
    takes the folder again. }
  if not Left then begin
    RegDeleteKeyIncludingSubkeys(HKCU, UNINSTALL_KEY);
    RemoveDir(ExpandConstant('{app}'));
  end;
  SuppressibleMsgBox('Voice Broker could not be installed: some of its files are missing or damaged. Nothing was started.' + #13#10 + #13#10 +
    'A virus scanner may have taken them. Look at what it says, then run this installer again.', mbError, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Update: Boolean;
  Again: String;
begin
  if CurStep <> ssPostInstall then Exit;
  Finished := True;
  Update := DirExists(Part(''));
  FirstTime := not Update;
  if ChangeOver then begin
    Discard(Part('.old'));                                  { what stays, the next run takes away }
    if not StartAgain then
      SuppressibleMsgBox('Voice Broker is updated, but it did not start again.' + #13#10 + #13#10 + 'Open it to see why.', mbInformation, MB_OK, IDOK);
    Exit;
  end;
  ExitCode := NOT_FINISHED;
  if not Update then
    TakeBack
  else if DirExists(Part('.old')) then
    { Neither is in its place, or the damaged one still is. The next run finds out which one is good. }
    SuppressibleMsgBox('The version from before could not be put back, so Voice Broker does not work right now. Your settings and records were not touched.' + #13#10 + #13#10 +
      'Restart the computer, then run this installer again. If Voice Broker ran before, open it afterwards and start it.', mbError, MB_OK, IDOK)
  else begin
    Discard(Part('.new'));
    if KnownVersion <> '' then RegWriteStringValue(HKCU, UNINSTALL_KEY, 'DisplayVersion', KnownVersion);
    Again := '';
    if not StartAgain then Again := ' It did not start again, so open it to see why.';
    SuppressibleMsgBox('The new version could not take its place, so the version from before is still there.' + Again + ' Your settings are the same.' + #13#10 + #13#10 +
      'Close Codex, Hermes and other assistants, then run this installer again.', mbError, MB_OK, IDOK);
  end;
end;

function GetCustomSetupExitCode: Integer;
begin
  Result := ExitCode;
end;

{ Always called at the end, also after an error or a cancel. The old program was never away. }
procedure DeinitializeSetup;
begin
  if not Finished and not StartAgain then
    SuppressibleMsgBox('Voice Broker was stopped for this and did not start again. Open it to see why.', mbInformation, MB_OK, IDOK);
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
var
  Icons, Existing, Starts: String;
begin
  Icons := 'Start menu';
  if WizardIsTaskSelected('desktopicon') then Icons := 'Start menu and desktop';
  Existing := '';
  Starts := 'No. You can switch that on later, in Voice Broker.';
  if FileExists(Part('\python\python.exe')) then begin
    Starts := 'As before. You can change that in Voice Broker.';
    Existing := 'There is already a version here' + NewLine + Space +
      'It is replaced. Your settings and records stay.' + NewLine + Space +
      'If it runs, it stops now and starts again afterwards. Open windows close.' + NewLine + Space +
      'Restart Codex, Hermes and other assistants that use it.' + NewLine + NewLine;
  end;
  Result := Existing + 'What' + NewLine + Space + '{#Name} {#Version}, a preview, with its own Python {#Python}' + NewLine + NewLine +
    'Where' + NewLine + Space + ExpandConstant('{app}') + NewLine + Space + 'About 75 MB, only for your user' + NewLine + NewLine +
    'Icons' + NewLine + Space + Icons + NewLine + NewLine +
    'Starts by itself' + NewLine + Space + Starts + NewLine + NewLine +
    'Goes online' + NewLine + Space + 'Not now. Later it contacts the ntfy server you enter.' + NewLine + NewLine +
    'Removing it' + NewLine + Space + 'Windows'' settings, Apps, Installed apps';
end;

{ The summary fits, so it needs no bars. Only the longer one before an update may need one, with a large font. }
procedure CurPageChanged(CurPageID: Integer);
var
  I: Integer;
begin
  if (CurPageID = wpFinished) and (ExitCode <> 0) then begin
    { It has just been told why. This page must not say that all went well, and it stays, so it also says what to do. }
    WizardForm.FinishedHeadingLabel.Caption := 'Voice Broker was not installed';
    WizardForm.FinishedLabel.Caption := 'Nothing new is on this computer. Your settings are the same.' + #13#10 + #13#10 +
      'Look at what your virus scanner says.' + #13#10 + 'Then run this installer again.';
    if FirstTime then begin
      if Left then
        WizardForm.FinishedLabel.Caption := 'Some of its files are left. They do not work.' + #13#10 + 'Your settings are the same.' + #13#10 + #13#10 +
          'Look at what your virus scanner says.' + #13#10 + 'Then run this installer again.';
    end else if DirExists(Part('.old')) then begin
      WizardForm.FinishedHeadingLabel.Caption := 'Voice Broker does not work right now';
      WizardForm.FinishedLabel.Caption := 'Your settings are the same.' + #13#10 + #13#10 +
        'Restart the computer.' + #13#10 + 'Then run this installer again.' + #13#10 + 'If Voice Broker ran before, open it and start it.';
    end else if DirExists(Part('')) then begin
      WizardForm.FinishedHeadingLabel.Caption := 'Voice Broker was not updated';
      WizardForm.FinishedLabel.Caption := 'The version from before is still there. Your settings are the same.' + #13#10 + #13#10 +
        'Close Codex, Hermes and other assistants.' + #13#10 + 'Then run this installer again.';
    end;
    for I := 0 to WizardForm.RunList.Items.Count - 1 do WizardForm.RunList.Checked[I] := False;
    WizardForm.RunList.Visible := False;
    WizardForm.FinishedLabel.Height := WizardForm.RunList.Top + WizardForm.RunList.Height - WizardForm.FinishedLabel.Top;
  end;
  if CurPageID <> wpReady then Exit;
  WizardForm.ReadyMemo.WordWrap := True;
  if FileExists(Part('\python\python.exe')) then
    WizardForm.ReadyMemo.ScrollBars := ssVertical
  else
    WizardForm.ReadyMemo.ScrollBars := ssNone;
end;

function InitializeUninstall: Boolean;
var
  Trouble: String;
begin
  if CheckForMutexes(MUTEX) then
    Trouble := 'Voice Broker is being installed or removed right now.' + #13#10 + #13#10 + 'Wait until that is done, then try again. Nothing was changed.'
  else begin
    CreateMutex(MUTEX);
    { Only what nothing can end. The broker itself is stopped later, after the question. }
    Trouble := Running(False);
    if Trouble <> AGENT_WORKS then Trouble := '';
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
    Trouble := FileInTheWay;
    if Trouble = '' then Trouble := StopAll(False);
    if (Trouble = '') and DirExists(Part('')) then begin
      { A name of its own, so that a version kept for a repair isn't touched before this is certain. From here on
        nothing of it runs, and nothing of it can start. }
      if not (Discard(Part('.gone')) and MoveAside('.gone')) then begin
        Trouble := IN_USE;
        if not DirExists(Part('')) then Trouble := NOT_BACK;
      end else if not Discard(Part('.gone')) and FileExists(Part('.gone\python\python.exe')) then begin
        Trouble := IN_USE;
        if not RenameSoon(Part('.gone'), Part('')) then Trouble := NOT_BACK;
      end;
    end;
    if Trouble <> '' then begin
      if not StartAgain then Trouble := Trouble + #13#10 + #13#10 + 'It was stopped for this and did not start again. Open it to see why.';
      SuppressibleMsgBox(Trouble, mbError, MB_OK, IDOK);
      Abort;
    end;
    { Only our own start entry, which the settings page writes, and our own icons. }
    if RegQueryStringValue(HKCU, RUN_KEY, 'VoiceBroker', Entry) and
       ((CompareText(Entry, Command('serve')) = 0) or ((Pos(Lowercase(Command('--profile ')), Lowercase(Entry)) = 1) and EndsWith(Entry, ' serve'))) then
      RegDeleteValue(HKCU, RUN_KEY, 'VoiceBroker');
    RemoveIcon('{userprograms}');
    RemoveIcon('{userdesktop}');
  end;
  if CurUninstallStep = usDone then begin
    if DirExists(ExpandConstant('{app}')) then
      SuppressibleMsgBox('Voice Broker is removed, but some of its files could not be deleted. Delete this folder yourself after a restart:' + #13#10 + ExpandConstant('{app}'), mbInformation, MB_OK, IDOK);
    Settings := ExpandConstant('{localappdata}\VoiceBroker');
    if DirExists(Settings) and not UninstallSilent then
      if TaskDialogMsgBox('Your settings and records are still here', Settings + #13#10 + #13#10 +
                'The access token for your phone messages is in there, too. Keep the folder if you want to install Voice Broker again. ' +
                'Otherwise delete it yourself.', mbInformation, MB_YESNO, ['Open the folder', 'Leave it there'], 0) = IDYES then
        ShellExec('open', Settings, '', '', SW_SHOW, ewNoWait, Code);
  end;
end;
