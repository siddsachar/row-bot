; =============================================================================
; Row-Bot v5.6.0-rc.5 - Inno Setup Script
; Self-contained per-user installer: bundles embedded Python with all pip
; packages pre-installed. No internet downloads at install time.
; =============================================================================
;
; Installs into %LOCALAPPDATA%\Programs\Row-Bot without administrator rights:
;   Row-Bot.exe                     starts the active version (installer\windows)
;   state.json                      names the active and previous versions
;   versions\<version>\app          the app payload
;   versions\<version>\python       embedded Python with the locked packages
;   versions\<version>\version.json
; See src/row_bot/install_layout.py for the layout contract.
;
; Prerequisites (placed in installer\build\ by build_installer.ps1):
;   build\python\       Embedded Python with all packages pre-installed
;   build\app\          The staged app payload with the client and compiled bytecode
;   build\Row-Bot.exe    The launcher, built with MSVC
;   build\version.json
;
; Compile through build_installer.ps1, which stages and validates the payload.
#ifndef AppStageDir
  #error AppStageDir is required. Run installer\build_installer.ps1 to stage and validate the app before compiling.
#endif

#ifnexist "build\python\Lib\site-packages\sentence_transformers\__init__.py"
  #error Embedded Python is missing sentence_transformers. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\langchain_huggingface\__init__.py"
  #error Embedded Python is missing langchain_huggingface. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\transformers\__init__.py"
  #error Embedded Python is missing transformers. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\torch\__init__.py"
  #error Embedded Python is missing torch. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\httpx\__init__.py"
  #error Embedded Python is missing httpx. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\keyring\__init__.py"
  #error Embedded Python is missing keyring. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\langchain_ollama\__init__.py"
  #error Embedded Python is missing langchain_ollama. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\langchain_openai\__init__.py"
  #error Embedded Python is missing langchain_openai. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\langchain_anthropic\__init__.py"
  #error Embedded Python is missing langchain_anthropic. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\langchain_google_genai\__init__.py"
  #error Embedded Python is missing langchain_google_genai. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\langchain_openrouter\__init__.py"
  #error Embedded Python is missing langchain_openrouter. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\langchain_xai\__init__.py"
  #error Embedded Python is missing langchain_xai. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\google\genai\__init__.py"
  #error Embedded Python is missing google.genai. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\openai\__init__.py"
  #error Embedded Python is missing openai. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\mcp\__init__.py"
  #error Embedded Python is missing mcp. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\youtube_search\__init__.py"
  #error Embedded Python is missing youtube_search. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\python\Lib\site-packages\youtube_transcript_api\__init__.py"
  #error Embedded Python is missing youtube_transcript_api. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\Row-Bot.exe"
  #error Row-Bot.exe is missing. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#ifnexist "build\version.json"
  #error build\version.json is missing. Run installer\build_installer.ps1 before compiling row_bot_setup.iss.
#endif

#define MyAppName      "Row-Bot"
#define MyAppVersion   "5.6.0-rc.5"
#define MyAppPublisher "Row-Bot"
#define MyAppURL       "https://row-bot.ai"
#define MyAppUserModelID "ai.row-bot.desktop"
; Each version lives in its own folder; state.json at the root names the active one.
#define VersionDir     "{app}\versions\" + MyAppVersion
; The AppId of the 5.x installers, which installed for all users (Program Files, HKLM).
#define LegacyUninstallKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}_is1"

[Setup]
AppId={{A1B2C3D4-E5F6-7890-ABCD-EF1234567890}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
; Per user, no administrator rights: %LOCALAPPDATA%\Programs\Row-Bot.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#MyAppName}
; No wizard pages except the progress page.
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableFinishedPage=yes
ShowLanguageDialog=no
OutputDir=..\dist
OutputBaseFilename=Row-Bot-{#MyAppVersion}-Windows-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\row-bot.ico
UninstallDisplayIcon={app}\Row-Bot.exe
UninstallDisplayName={#MyAppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
; [Code] closes Row-Bot before anything is copied (Windows finds nothing to close: every version has its own
; folder and Row-Bot.exe is moved aside) and starts the new version when it is done.
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
; The progress page says what it is doing in a few plain steps, not every file it copies (B356).
StatusClosingApplications=Closing Row-Bot...
StatusCreateDirs=Copying Row-Bot...
StatusExtractFiles=Copying Row-Bot...
StatusCreateIcons=Creating shortcuts...
StatusCreateIniEntries=Finishing up...
StatusCreateRegistryEntries=Finishing up...
StatusRegisterFiles=Finishing up...
StatusSavingUninstall=Finishing up...
StatusRollback=Undoing the changes...
; Asked by the uninstaller itself after [Code] AskAboutData, whichever answer that got.
ConfirmUninstall=Remove the %1 app from this computer now?%n%nYour data stays, unless you just chose to delete it.

[InstallDelete]
; Reinstalling a version replaces its folder whole, so nothing a build no
; longer ships stays behind. User data lives in the profile folder, never
; under {app}.
Type: filesandordirs; Name: "{app}\versions\{#MyAppVersion}"

[Files]
; App payload staged from scripts/app_payload_manifest.py, with the client and compiled bytecode.
Source: "{#AppStageDir}\*";       DestDir: "{#VersionDir}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
; Embedded Python with all packages pre-installed.
Source: "build\python\*";         DestDir: "{#VersionDir}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "build\version.json";     DestDir: "{#VersionDir}"; Flags: ignoreversion
; Runs the server beside python.exe, so Windows Firewall names Row-Bot, not Python (B355).
Source: "build\Row-Bot Server.exe"; DestDir: "{#VersionDir}\python"; Flags: ignoreversion
; Last, so the shortcuts don't open the earlier version while this one is copied.
Source: "build\Row-Bot.exe";      DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\Row-Bot.exe"; AppUserModelID: "{#MyAppUserModelID}"; Comment: "Launch Row-Bot"
; The desktop shortcut comes with the first install only: an upgrade never brings back one the user removed.
Name: "{autodesktop}\{#MyAppName}";  Filename: "{app}\Row-Bot.exe"; AppUserModelID: "{#MyAppUserModelID}"; Comment: "Launch Row-Bot"; Check: IsFirstInstall

[Registry]
; row-bot:// install links (EC-M1): a web page's "Add to Row-Bot" opens Add from link or file, filled in, for the
; person to look up and review. The link is passed alone; launcher.py refuses one with anything beside it.
Root: HKA; Subkey: "Software\Classes\row-bot"; ValueType: string; ValueName: ""; ValueData: "URL:Row-Bot"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\row-bot"; ValueType: string; ValueName: "URL Protocol"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\row-bot\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\Row-Bot.exe"",0"
Root: HKA; Subkey: "Software\Classes\row-bot\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Row-Bot.exe"" --open-link ""%1"""

[UninstallDelete]
; The whole install root: every version, state.json and Row-Bot.exe. Never the
; user's data in %USERPROFILE%\.row-bot, unless the person chooses to delete it
; when uninstalling ([Code] AskAboutData).
Type: filesandordirs; Name: "{app}\versions"
; Background updates keep their downloads and engine state here (src/row_bot/updates).
Type: filesandordirs; Name: "{app}\.updates"
Type: files; Name: "{app}\state.json"
Type: files; Name: "{app}\.state.*.tmp"
; Left by Setup (5.5 and earlier) when it couldn't replace state.json.
Type: files; Name: "{app}\state.json.setup.tmp"
Type: files; Name: "{app}\Row-Bot.exe.*.old"
Type: dirifempty; Name: "{app}"

[Code]
const
  MOVEFILE_REPLACE_EXISTING = $1;
  MOVEFILE_WRITE_THROUGH = $8;
  SNAPSHOT_PROCESSES = $2;
  QUERY_LIMITED_INFORMATION = $1000;
  MESSAGE_CLOSE = $10;
  { Row-Bot's own Quit is forced after 75 seconds; a little longer than that. }
  CLOSE_LIMIT = 100000;
  { Asked again this often: a Row-Bot that is still starting can't quit yet. }
  ASK_AGAIN = 20000;
  { Setup's exit code when it installed this version but couldn't make it the one that opens. }
  EXIT_NOT_RECORDED = 20;

type
  { PROCESSENTRY32W }
  TProcessEntry = record
    Size: DWORD;
    Usage: DWORD;
    ProcessID: DWORD;
    DefaultHeapID: UINT_PTR;
    ModuleID: DWORD;
    Threads: DWORD;
    ParentProcessID: DWORD;
    BasePriority: Longint;
    Flags: DWORD;
    ExeFile: array[0..259] of Char;
  end;

function MoveFileEx(ExistingFileName, NewFileName: string; Flags: Cardinal): Boolean;
  external 'MoveFileExW@kernel32.dll stdcall';
function CreateToolhelp32Snapshot(Flags, ProcessID: DWORD): THandle;
  external 'CreateToolhelp32Snapshot@kernel32.dll stdcall';
function Process32First(Snapshot: THandle; var Entry: TProcessEntry): BOOL;
  external 'Process32FirstW@kernel32.dll stdcall';
function Process32Next(Snapshot: THandle; var Entry: TProcessEntry): BOOL;
  external 'Process32NextW@kernel32.dll stdcall';
function OpenProcess(Access: DWORD; Inherit: BOOL; ProcessID: DWORD): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function QueryFullProcessImageName(Process: THandle; Flags: DWORD; Name: string; var Size: DWORD): BOOL;
  external 'QueryFullProcessImageNameW@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';
function GetTickCount: DWORD;
  external 'GetTickCount@kernel32.dll stdcall';
{ WindowName is a pointer, always 0 here (any title). }
function FindWindowEx(Parent, After: HWND; ClassName: string; WindowName: UINT_PTR): HWND;
  external 'FindWindowExW@user32.dll stdcall';
function GetWindowThreadProcessId(Window: HWND; var ProcessID: DWORD): DWORD;
  external 'GetWindowThreadProcessId@user32.dll stdcall';

var
  FirstInstall: Boolean;
  { A silent Setup stops before it copies anything, without a window. }
  StopQuietly: Boolean;
  LegacyInstallPending: Boolean;
  { The person chose, when uninstalling, to delete Row-Bot's data folder too (S10). }
  DeleteDataFolder: Boolean;
  { An earlier Row-Bot (this user's, or a 5.x install for all users) is being replaced. }
  Updating: Boolean;
  { This version is the one Row-Bot.exe starts (state.json). }
  Recorded: Boolean;
  { Where Row-Bot.exe was, and the name it has while its replacement is installed. }
  LauncherPath, LauncherAside: string;

function HasParam(const Name: string): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then
    begin
      Result := True;
      Exit;
    end;
end;

function ShouldLaunch: Boolean;
begin
  Result := not HasParam('/NOLAUNCH');
end;

function IsFirstInstall: Boolean;
begin
  Result := FirstInstall;
end;

function LegacyInstallPresent: Boolean;
begin
  Result := RegKeyExists(HKLM64, '{#LegacyUninstallKey}') or RegKeyExists(HKLM32, '{#LegacyUninstallKey}');
end;

function LegacyUninstaller: string;
begin
  if not RegQueryStringValue(HKLM64, '{#LegacyUninstallKey}', 'UninstallString', Result) then
    if not RegQueryStringValue(HKLM32, '{#LegacyUninstallKey}', 'UninstallString', Result) then
      Result := '';
  Result := RemoveQuotes(Result);
end;

{ Removes a Row-Bot installed for all users by an earlier installer, with one
  administrator prompt, so Apps & features does not list Row-Bot twice. Returns
  False when it is still there: the prompt was declined, or the user is not an
  administrator. The per-user install goes ahead anyway; state.json records
  legacy_install_pending so the app can offer to remove it later. }
function RemoveLegacyInstall: Boolean;
var
  Uninstaller: string;
  ResultCode, Waited: Integer;
  Started: Boolean;
begin
  Result := True;
  if not LegacyInstallPresent then
    Exit;
  Uninstaller := LegacyUninstaller;
  Log('Removing the Row-Bot installed for all users: ' + Uninstaller);
  if (Uninstaller <> '') and FileExists(Uninstaller) then
    Started := ShellExec('runas', Uninstaller, '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode)
  else
    { Its folder is gone already: only the Apps & features entry is left. }
    Started := ShellExec('runas', ExpandConstant('{sys}\reg.exe'),
      'delete "HKLM\{#LegacyUninstallKey}" /f /reg:64', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  if not Started then
  begin
    { A [Code] line must not start with "[": Inno Setup would read it as a section. }
    Log(Format('Could not remove the earlier Row-Bot (%d: %s); installing for this user anyway', [ResultCode,
      SysErrorMessage(ResultCode)]));
    Result := False;
    Exit;
  end;
  { The uninstaller hands over to a copy of itself, so wait until its entry is gone. }
  Waited := 0;
  while LegacyInstallPresent and (Waited < 180000) do
  begin
    Sleep(500);
    Waited := Waited + 500;
  end;
  Result := not LegacyInstallPresent;
  if Result then
    Log('The Row-Bot installed for all users was removed.')
  else
    Log('The Row-Bot installed for all users is still there; installing for this user anyway');
end;

{ The program a process runs, as a full path; '' for one of Windows' or another person's. }
function ProgramOf(ProcessID: DWORD): string;
var
  Process: THandle;
  Size: DWORD;
begin
  Result := '';
  Process := OpenProcess(QUERY_LIMITED_INFORMATION, False, ProcessID);
  if Process = 0 then
    Exit;
  Size := 1024;
  SetLength(Result, Size);
  if QueryFullProcessImageName(Process, 0, Result, Size) then
    SetLength(Result, Size)
  else
    Result := '';
  CloseHandle(Process);
end;

{ Every program that runs from Folder, as "pid path". Only this path makes a program Row-Bot's. }
function ProgramsFrom(const Folder: string): TArrayOfString;
var
  Snapshot: THandle;
  Entry: TProcessEntry;
  More: Boolean;
  Path: string;
begin
  SetArrayLength(Result, 0);
  Snapshot := CreateToolhelp32Snapshot(SNAPSHOT_PROCESSES, 0);
  Entry.Size := SizeOf(Entry);
  More := Process32First(Snapshot, Entry);
  if not More then
    Log('Could not list the running programs');
  while More do
  begin
    Path := ProgramOf(Entry.ProcessID);
    if Pos(Lowercase(AddBackslash(Folder)), Lowercase(Path)) = 1 then
    begin
      SetArrayLength(Result, GetArrayLength(Result) + 1);
      Result[GetArrayLength(Result) - 1] := IntToStr(Entry.ProcessID) + ' ' + Path;
    end;
    More := Process32Next(Snapshot, Entry);
  end;
  CloseHandle(Snapshot);
end;

{ The hidden window with which a running Row-Bot.exe (5.5 and later) takes Windows' polite close, or 0. }
function CloseWindowOf(ProcessID: Longint): HWND;
var
  Owner: DWORD;
begin
  Result := FindWindowEx(0, 0, 'RowBotLauncherClose', 0);
  while Result <> 0 do
  begin
    Owner := 0;
    GetWindowThreadProcessId(Result, Owner);
    if Owner = ProcessID then
      Exit;
    Result := FindWindowEx(0, Result, 'RowBotLauncherClose', 0);
  end;
end;

{ Whether the Row-Bot in App is open. An editor's bridge (Row-Bot.exe mcp) and a command in a terminal aren't:
  they run beside the app and keep the version they started with. With Ask, an open Row-Bot is asked to quit, as
  its icon's Quit does: Row-Bot.exe runs its own version's --quit, on the data folder it was opened with. CanAsk
  comes back True when one of them can be asked (5.5 and later). Nothing is ever ended by force. }
function RowBotOpen(const App: string; Ask: Boolean; var CanAsk: Boolean): Boolean;
var
  Running: TArrayOfString;
  I, Space: Integer;
  Name: string;
  Window: HWND;
begin
  Result := False;
  Running := ProgramsFrom(App);
  for I := 0 to GetArrayLength(Running) - 1 do
  begin
    Space := Pos(' ', Running[I]);
    Name := Lowercase(ExtractFileName(Running[I]));
    if Name = 'row-bot server.exe' then
      Result := True
    { "Row-Bot.exe", or the name an install gave it while it ran. }
    else if Pos('row-bot.exe', Name) = 1 then
    begin
      Window := CloseWindowOf(StrToInt(Copy(Running[I], 1, Space - 1)));
      if Window <> 0 then
      begin
        Result := True;
        if not Ask then
          CanAsk := True
        else if PostMessage(Window, MESSAGE_CLOSE, 0, 0) then
        begin
          CanAsk := True;
          Log('Asked Row-Bot to quit: ' + Running[I]);
        end
        else
          Log('Row-Bot could not be asked to quit: ' + Running[I]);
      end
      { 5.2 to 5.4 can't be asked; this name says that one of them is open. }
      else if CheckForMutexes('RowBotLauncher') then
        Result := True;
    end;
  end;
end;

{ Closes the Row-Bot in App and waits until it has closed; False when it is still open at the limit. }
function CloseRowBot(const App: string): Boolean;
var
  Page: TOutputMarqueeProgressWizardPage;
  Began, LastAsked, Limit: DWORD;
  CanAsk: Boolean;
  Left: TArrayOfString;
  I: Integer;
begin
  CanAsk := False;
  Result := not RowBotOpen(App, True, CanAsk);
  if Result then
    Exit;
  Limit := CLOSE_LIMIT;
  { One that can't be asked closes only when the person quits it. A silent run waits: whoever started it may be
    on its way out (an updater). }
  if not CanAsk and not WizardSilent then
    Limit := 2000;
  Page := CreateOutputMarqueeProgressPage('Closing Row-Bot', 'Setup closes Row-Bot before it installs this version.');
  Page.SetText('Row-Bot is saving and closing. This can take a minute.', '');
  Page.Show;
  try
    Began := GetTickCount;
    LastAsked := Began;
    while not Result and (GetTickCount - Began < Limit) do
    begin
      for I := 1 to 5 do
      begin
        Page.Animate;
        Sleep(100);
      end;
      if GetTickCount - LastAsked >= ASK_AGAIN then
      begin
        LastAsked := GetTickCount;
        Result := not RowBotOpen(App, True, CanAsk);
      end
      else
        Result := not RowBotOpen(App, False, CanAsk);
    end;
  finally
    Page.Hide;
  end;
  if Result then
    Log(Format('Row-Bot closed after %d ms', [GetTickCount - Began]))
  else
    Log(Format('Row-Bot is still open after %d ms', [GetTickCount - Began]));
  Left := ProgramsFrom(App);
  for I := 0 to GetArrayLength(Left) - 1 do
    Log('Still running, left alone: ' + Left[I]);
end;

{ The folder of the Row-Bot installed for all users, or ''. }
function LegacyFolder: string;
begin
  Result := '';
  if LegacyInstallPresent and (LegacyUninstaller <> '') then
    Result := RemoveBackslash(ExtractFilePath(LegacyUninstaller));
end;

{ An uninstall that is still going would delete what Setup copies. The mutex is 5.6's; the title is every version's. }
function Uninstalling: Boolean;
begin
  Result := CheckForMutexes('RowBotUninstaller') or (FindWindowByWindowName('Row-Bot Uninstall') <> 0);
end;

{ '' once no uninstall of Row-Bot is running, else why Setup stops here. }
function WaitForUninstall: string;
var
  Waited: Integer;
begin
  Result := '';
  Waited := 0;
  while Uninstalling do
  begin
    if WizardSilent and (Waited < CLOSE_LIMIT) then
    begin
      Sleep(500);
      Waited := Waited + 500;
    end
    else if WizardSilent then
    begin
      Result := 'Row-Bot is still being uninstalled, so nothing was installed. Run Setup again when that has finished.';
      Log(Result);
      Exit;
    end
    else if MsgBox('Row-Bot is being uninstalled.' + #13#10#13#10 + 'Let that finish, and close its last message. ' +
      'Then choose Retry.', mbInformation, MB_RETRYCANCEL) = IDCANCEL then
    begin
      Log('The person stopped Setup because an uninstall is still going; nothing was installed.');
      Result := 'Nothing was installed. Run Setup again when Row-Bot has been uninstalled.';
      Exit;
    end;
  end;
end;

{ Nothing is installed over a Row-Bot that is open: the new version would only bring the old one's window forward.
  '' once every Row-Bot has closed, else why Setup stops here (it has changed nothing yet). }
function CloseEveryRowBot: string;
var
  App, Legacy: string;
begin
  Result := WaitForUninstall;
  if Result <> '' then
    Exit;
  App := ExpandConstant('{app}');
  while not CloseRowBot(App) do
  begin
    if WizardSilent then
    begin
      Log('Row-Bot is still open, so nothing was installed. Quit Row-Bot and run Setup again.');
      Result := 'Row-Bot is still open, so nothing was installed. Quit Row-Bot and run Setup again.';
      Exit;
    end;
    if MsgBox('Row-Bot is still open.' + #13#10#13#10 + 'Quit it from its icon in the notification area, by the clock, ' +
      'then choose Retry.' + #13#10#13#10 + 'Cancel stops Setup. Nothing has changed yet: the Row-Bot you have stays as it is.',
      mbInformation, MB_RETRYCANCEL) = IDCANCEL then
    begin
      Log('The person stopped Setup because Row-Bot is still open; nothing was installed.');
      Result := 'Nothing was installed, and the Row-Bot you have is unchanged. To install this version, quit Row-Bot ' +
        'and run Setup again.';
      Exit;
    end;
  end;
  { 5.0 and 5.1, installed for all users, can't be asked either. Their own updater runs Setup silently and quits. }
  Legacy := LegacyFolder;
  if WizardSilent or (Legacy = '') then
    Exit;
  while GetArrayLength(ProgramsFrom(Legacy)) > 0 do
    if MsgBox('An earlier Row-Bot is open.' + #13#10#13#10 + 'Quit it from its icon in the notification area, by the clock, ' +
      'then choose Retry.' + #13#10#13#10 + 'Cancel stops Setup. Nothing has changed yet: the Row-Bot you have stays as it is.',
      mbInformation, MB_RETRYCANCEL) = IDCANCEL then
    begin
      Log('The person stopped Setup because the Row-Bot installed for all users is open; nothing was installed.');
      Result := 'Nothing was installed, and the Row-Bot you have is unchanged. To install this version, quit Row-Bot ' +
        'and run Setup again.';
      Exit;
    end;
end;

{ Row-Bot.exe is renamed, not replaced: an editor's bridge may still run it, and it comes back if Setup stops
  (DeinitializeSetup). ForgetOldLaunchers deletes the old copies when the install is done. }
procedure MoveLauncherAside;
begin
  LauncherPath := ExpandConstant('{app}\Row-Bot.exe');
  if not FileExists(LauncherPath) then
    Exit;
  LauncherAside := LauncherPath + '.' + GetDateTimeString('yyyymmddhhnnsszzz', #0, #0) + '.old';
  if MoveFileEx(LauncherPath, LauncherAside, MOVEFILE_WRITE_THROUGH) then
    Log('Moved Row-Bot.exe aside')
  else
  begin
    LauncherAside := '';
    Log('Could not move Row-Bot.exe aside');
  end;
end;

{ Row-Bot.exe copies an install renamed; one that still runs stays until the next install. }
procedure ForgetOldLaunchers;
var
  Found: TFindRec;
begin
  if FindFirst(ExpandConstant('{app}\Row-Bot.exe.*.old'), Found) then
  try
    repeat
      DeleteFile(ExpandConstant('{app}\') + Found.Name);
    until not FindNext(Found);
  finally
    FindClose(Found);
  end;
end;

{ Setup stopped, or the person cancelled, before the new Row-Bot.exe was in place: the Row-Bot that was there
  still opens. }
procedure DeinitializeSetup;
begin
  if (LauncherAside <> '') and FileExists(LauncherAside) and not FileExists(LauncherPath) then
    if MoveFileEx(LauncherAside, LauncherPath, MOVEFILE_WRITE_THROUGH) then
      Log('Put the earlier Row-Bot.exe back')
    else
      Log('Could not put the earlier Row-Bot.exe back');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := CloseEveryRowBot;
  StopQuietly := (Result <> '') and WizardSilent;
  { Inno shows this text in a window even with /SILENT, which nobody may be there to close. }
  if StopQuietly then
    Result := '';
  if StopQuietly or (Result <> '') then
    Exit;
  FirstInstall := not FileExists(ExpandConstant('{app}\state.json')) and
    not FileExists(ExpandConstant('{app}\Row-Bot.exe'));
  Updating := not FirstInstall or LegacyInstallPresent;
  LegacyInstallPending := not RemoveLegacyInstall;
  MoveLauncherAside;
end;

{ Whether state.json names this version as the one to start. }
function StateNamesThisVersion: Boolean;
var
  Text: AnsiString;
begin
  Result := LoadStringFromFile(ExpandConstant('{app}\state.json'), Text) and
    (Pos('"active": "{#MyAppVersion}"', Text) > 0);
end;

{ state.json: this version becomes active and the one it replaces stays as
  previous (src/row_bot/install_layout.py, run by the version just installed).
  Older versions are deleted. False when Row-Bot.exe would still start another version. }
function RecordInstall: Boolean;
var
  Python, Params, State, Pending: string;
  ResultCode, Attempt: Integer;
begin
  Python := ExpandConstant('{#VersionDir}\python\python.exe');
  Params := '-I -S "' + ExpandConstant('{#VersionDir}\app\src\row_bot\install_layout.py') +
    '" record-install --root "' + ExpandConstant('{app}') + '" --kind windows --version {#MyAppVersion} --prune';
  Pending := '';
  if LegacyInstallPending then
  begin
    Params := Params + ' --legacy-install-pending';
    Pending := ', "legacy_install_pending": true';
  end;
  Result := Exec(Python, Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0) and
    StateNamesThisVersion;
  if Result then
  begin
    Log('Recorded the install in state.json');
    Exit;
  end;
  Log(Format('install_layout record-install failed (%d); writing a minimal state.json', [ResultCode]));
  State := ExpandConstant('{app}\state.json');
  { A program that has the file open (an antivirus scan) lets go of it within seconds. }
  for Attempt := 1 to 40 do
  begin
    if SaveStringToFile(State + '.setup.tmp', '{"schema": 1, "active": "{#MyAppVersion}", "previous": null, ' +
      '"ready": null, "pending_verification": false, "unverified_launches": 0, "last_rollback": null' + Pending + '}' + #10,
      False) then
      MoveFileEx(State + '.setup.tmp', State, MOVEFILE_REPLACE_EXISTING or MOVEFILE_WRITE_THROUGH);
    Result := StateNamesThisVersion;
    if Result then
      Exit;
    Sleep(250);
  end;
  DeleteFile(State + '.setup.tmp');
  Log('Could not record the install: state.json does not name {#MyAppVersion}');
end;

{ Starts the version just recorded, also after /SILENT and /VERYSILENT (the 5.1 updater runs this installer
  silently). /NOLAUNCH skips it (CI smokes). }
procedure StartRowBot;
var
  App: string;
  ResultCode: Integer;
begin
  App := ExpandConstant('{app}');
  { One opened from the taskbar while the files were copied: it would only be brought forward. }
  CloseRowBot(App);
  WizardForm.StatusLabel.Caption := 'Starting Row-Bot...';
  if ExecAsOriginalUser(App + '\Row-Bot.exe', '', App, SW_SHOWNORMAL, ewNoWait, ResultCode) then
    Log('Started Row-Bot {#MyAppVersion}')
  else
    Log(Format('Could not start Row-Bot (%d: %s)', [ResultCode, SysErrorMessage(ResultCode)]));
end;

procedure InitializeWizard;
begin
  { One status line, no file names (B356). }
  WizardForm.FilenameLabel.Visible := False;
end;

{ Before Install is pressed, a person whose Row-Bot is open reads what closing it stops. While an update runs,
  the page says that Row-Bot is closed on purpose and comes back by itself (B358); by then it has closed. }
procedure CurPageChanged(CurPageID: Integer);
var
  CanAsk: Boolean;
  First: string;
begin
  if CurPageID = wpReady then
  begin
    CanAsk := False;
    if not RowBotOpen(ExpandConstant('{app}'), False, CanAsk) then
      Exit;
    First := 'Row-Bot is open. Quit it from its icon in the notification area, by the clock, then click Install.';
    if CanAsk then
      First := 'Row-Bot is open. When you click Install, Setup closes it first.';
    WizardForm.ReadyLabel.Caption := First + #13#10#13#10 + 'Closing it stops a reply, workflow or other work it is ' +
      'doing now, so let that finish, and send what you are typing. Your chats, memories and settings stay.';
    { Its own height is one line. }
    WizardForm.ReadyLabel.AdjustHeight;
    Exit;
  end;
  if CurPageID <> wpInstalling then
    Exit;
  if Updating then
  begin
    WizardForm.PageNameLabel.Caption := 'Updating Row-Bot';
    WizardForm.PageDescriptionLabel.Caption :=
      'Row-Bot is closed while the update installs. It opens again by itself when this finishes.';
  end
  else
  begin
    WizardForm.PageNameLabel.Caption := 'Installing Row-Bot';
    WizardForm.PageDescriptionLabel.Caption := 'Row-Bot opens by itself when this finishes.';
  end;
end;

{ First this version becomes the one that opens, then Row-Bot starts: started first, Row-Bot.exe would open the
  version before it. }
procedure CurStepChanged(CurStep: TSetupStep);
begin
  { Before anything is copied: a silent Setup ends here with exit code 3; the reason is in its log. }
  if (CurStep = ssInstall) and StopQuietly then
    Abort;
  if CurStep <> ssPostInstall then
    Exit;
  WizardForm.StatusLabel.Caption := 'Getting Row-Bot ready...';
  ForgetOldLaunchers;
  Recorded := RecordInstall;
  if not Recorded then
  begin
    if not WizardSilent then
      MsgBox('Row-Bot {#MyAppVersion} is copied, but Setup couldn''t make it the version that opens, because another ' +
        'program is using ' + ExpandConstant('{app}\state.json') + '. Run Setup again.', mbError, MB_OK);
  end
  else if ShouldLaunch then
    StartRowBot;
end;

{ 0 when this version is installed and is the one that opens. }
function GetCustomSetupExitCode: Integer;
begin
  Result := 0;
  if not Recorded then
    Result := EXIT_NOT_RECORDED;
end;

{ Row-Bot's data folder: chats, memories, settings and what it downloads. }
function DataFolder: string;
begin
  Result := '';
  if GetEnv('USERPROFILE') <> '' then
    Result := AddBackslash(GetEnv('USERPROFILE')) + '.row-bot';
end;

{ The bytes in a folder. A link or junction is not followed: what it points to isn't in the folder. }
function FolderBytes(const Dir: string): Int64;
var
  Found: TFindRec;
  High: Int64;
begin
  Result := 0;
  if FindFirst(Dir + '\*', Found) then
  try
    repeat
      if (Found.Name <> '.') and (Found.Name <> '..') then
      begin
        if Found.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then
        begin
          if Found.Attributes and FILE_ATTRIBUTE_REPARSE_POINT = 0 then
            Result := Result + FolderBytes(Dir + '\' + Found.Name);
        end
        else
        begin
          High := Found.SizeHigh;
          Result := Result + High * 65536 * 65536 + Found.SizeLow;
        end;
      end;
    until not FindNext(Found);
  finally
    FindClose(Found);
  end;
end;

function SizeWords(const Bytes: Int64): string;
var
  Tenths: Int64;
begin
  if Bytes >= 1073741824 then
  begin
    Tenths := (Bytes * 10) div 1073741824;
    Result := IntToStr(Tenths div 10) + '.' + IntToStr(Tenths mod 10) + ' GB';
  end
  else if Bytes >= 1048576 then
    Result := IntToStr(Bytes div 1048576) + ' MB'
  else
    Result := 'under 1 MB';
end;

{ The models-and-runtimes folder the person chose in Settings > Storage, or '' (it's in the data folder). }
function ChosenModelsFolder(const Data: string): string;
var
  Text: AnsiString;
  Start: Integer;
begin
  Result := '';
  if not LoadStringFromFile(Data + '\downloads_location.json', Text) then
    Exit;
  Start := Pos('"path": "', Text);
  if Start = 0 then
    Exit;
  Result := Copy(Text, Start + 9, Length(Text));
  if Pos('"', Result) = 0 then
  begin
    Result := '';
    Exit;
  end;
  Result := Copy(Result, 1, Pos('"', Result) - 1);
  StringChangeEx(Result, '\\', '\', True);
  if not DirExists(Result) then
    Result := '';
end;

{ Says what stays (S10) and offers to delete the data folder too; keeping it is the default.
  False cancels the uninstall. }
function AskAboutData: Boolean;
var
  Data, Files, Models, Stays: string;
begin
  Result := True;
  Data := DataFolder;
  if (Data = '') or not DirExists(Data) then
    Exit;
  Stays := 'Chats, memories, settings and downloads: ' + Data + ' (' + SizeWords(FolderBytes(Data)) + ')';
  Files := AddBackslash(GetEnv('USERPROFILE')) + 'Documents\Row-Bot';
  if DirExists(Files) then
    Stays := Stays + #13#10 + 'Your files: ' + Files + ' (' + SizeWords(FolderBytes(Files)) + ')';
  Models := ChosenModelsFolder(Data);
  if Models <> '' then
    Stays := Stays + #13#10 + 'Models and runtimes: ' + Models;
  case TaskDialogMsgBox('Keep Row-Bot''s data?',
    'Uninstalling removes the app. These stay on this computer:' + #13#10#13#10 + Stays + #13#10#13#10 +
    'Your files and models always stay.',
    mbConfirmation, MB_YESNOCANCEL, ['Uninstall and keep my data',
      'Uninstall and delete my data' + #10 + 'Deletes ' + Data + ' for good.'], 0) of
    IDCANCEL:
      Result := False;
    IDNO:
      DeleteDataFolder := MsgBox('Delete ' + Data + ' for good? Your chats, memories and settings can''t be brought back.',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  end;
end;

function InitializeUninstall: Boolean;
begin
  Result := True;
  while not UninstallSilent and CheckForMutexes('RowBotLauncher') do
    if MsgBox('Row-Bot is running. Quit it from its icon in the notification area, then click OK.',
      mbInformation, MB_OKCANCEL) = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
  { Setup waits while this uninstall runs. }
  CreateMutex('RowBotUninstaller');
  { A silent uninstall (the updater, CI) never asks and never deletes the data. }
  if not UninstallSilent then
    Result := AskAboutData;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  { DelTree removes a link or junction but never what it points to. }
  if (CurUninstallStep = usPostUninstall) and DeleteDataFolder then
    if not DelTree(DataFolder, True, True, True) then
      MsgBox('Some of Row-Bot''s data couldn''t be deleted, perhaps because a file is open. You can delete what is left: ' +
        DataFolder, mbInformation, MB_OK);
end;
