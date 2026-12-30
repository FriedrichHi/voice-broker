# Runs as an ordinary user on GitHub's Windows machine, started by try.ps1. Never on a computer in use:
# it installs, updates and removes Voice Broker, and makes up a profile.
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Trials)
$ErrorActionPreference = 'Stop'
$app = Join-Path $env:LOCALAPPDATA 'Programs\Voice Broker'
$python = Join-Path $app 'program\python\python.exe'
$pythonw = Join-Path $app 'program\python\pythonw.exe'
$settings = Join-Path $env:LOCALAPPDATA 'VoiceBroker'
$icon = Join-Path ([Environment]::GetFolderPath('Programs')) 'Voice Broker.lnk'
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$old = Join-Path $env:LOCALAPPDATA 'VoiceBrokerRuntime'

function Assert([bool]$Fine, [string]$What) { if ($Fine) { "ok    $What" } else { throw "FAILED: $What" } }
# Not -Wait: that also waits for everything the program started, such as the broker that runs again after an update.
function Wait-Only($Process, [int]$Seconds = 240) {
    $null = $Process.Handle          # without this the exit code gets lost
    if (!$Process.WaitForExit($Seconds * 1000)) { throw "FAILED: still running after $Seconds seconds" }
    return $Process.ExitCode
}
function Install([string]$File = $Setup, [string[]]$More = @()) {
    $log = Join-Path $env:TEMP 'setup.log'
    $p = Start-Process -FilePath $File -ArgumentList (@('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$log`"") + $More) -PassThru
    $code = Wait-Only $p
    if ($code) { Get-Content $log | Select-Object -Last 15 | Out-Host }
    return $code
}
function Remove {
    $p = Start-Process (Join-Path $app 'unins000.exe') -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=`"$(Join-Path $env:TEMP 'remove.log')`"" -PassThru
    return Wait-Only $p
}
# Says what is left, and who might hold it.
function Test-Gone {
    if (Wait-For { !(Test-Path $app) }) { return $true }
    Get-ChildItem $app -Recurse -Force | Select-Object -First 20 -ExpandProperty FullName | Out-Host
    Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python|unins|_iu' -or $_.CommandLine -like '*Voice*' } | ForEach-Object { "$($_.ProcessId) $($_.Name) $($_.CommandLine)" } | Out-Host
    Get-Content (Join-Path $env:TEMP 'remove.log') | Select-String 'use|left|delet.*fail|fail|put back|quit' | Select-Object -Last 25 | Out-Host
    return $false
}
function Running { @(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like "$app\*" }) }
function Wait-For([scriptblock]$Test, [int]$Seconds = 40) {
    for ($i = 0; $i -lt $Seconds * 2; $i++) { if (& $Test) { return $true }; Start-Sleep -Milliseconds 500 }
    return $false
}
function Test-Broker([string[]]$Which = @()) {
    $ErrorActionPreference = 'Continue'
    & $python -I -m voice_broker.desktop @Which doctor 2>$null | Out-Null
    return $LASTEXITCODE -eq 0
}
function Entry { (Get-ItemProperty -Path $run -ErrorAction SilentlyContinue).VoiceBroker }

$me = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
Assert (!$me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) 'this is an ordinary user'
New-Item -ItemType Directory -Path $old | Out-Null
Set-Content (Join-Path $old 'mine.txt') 'from the source code'
New-Item -ItemType Directory -Force (Join-Path $old 'Scripts'), (Join-Path $old 'Lib\site-packages\voice_broker') | Out-Null
Set-Content (Join-Path $old 'Scripts\pythonw.exe') 'made up'

# A folder with somebody's files in it, given by hand.
$foreign = Join-Path $env:TEMP 'mine'
foreach ($name in 'python', 'program') {
    New-Item -ItemType Directory -Path (Join-Path $foreign $name) | Out-Null
    Set-Content (Join-Path $foreign "$name\keep.txt") 'mine'
}
Assert ((Install -More "/DIR=`"$foreign`"") -ne 0) 'refuses a folder that holds other files'
Assert (@(Get-ChildItem $foreign -Recurse -File).Count -eq 2) 'and leaves those files alone'

# A first installation whose program is damaged.
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9) 'a damaged first installation says so'
Assert (!(Test-Path (Join-Path $app 'program')) -and !(Test-Path (Join-Path $app 'program.new')) -and !(Test-Path $icon)) 'and leaves nothing that could be opened'
Assert (!(Test-Path $app) -and !(Test-Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1')) 'and Windows does not list it'

# The installer that sees nothing and believes nobody. Windows has to stop it: the file of a running program
# can't be opened for writing. Whoever runs there may be an agent.
$blind = Join-Path $Trials 'trial-blind.exe'
$uninstall = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1'
Assert ((Install $blind) -eq 0) 'a first installation works'
$somebody = Start-Process $python -ArgumentList '-I', '-c', '"import time; time.sleep(900)"' -PassThru -WindowStyle Hidden
Start-Sleep 2
Assert ((Install $blind) -ne 0) 'an update that notices nothing is still refused while something runs'
Assert ((Test-Path $python) -and !(Test-Path "$app\program.old")) 'and the program is in its place'
$said = Get-Content (Join-Path $env:TEMP 'setup.log') -Raw
Assert ($said -like "*In use: $app\program\python\*" -and $said -notlike '*\program.old\python\*') 'where it was all the time'
$code = Remove
Assert ($code -ne 0 -and !$somebody.HasExited) "and so is removing, with exit code $code"
& $python -I -c "import voice_broker.server, mcp, webauthn"
Assert ($LASTEXITCODE -eq 0 -and (Test-Path $icon) -and (Test-Path $uninstall)) 'and everything is still there'
Stop-Process -Id $somebody.Id
Start-Sleep 1
Assert ((Install) -eq 0) 'the real installer goes over it'

# The computer went off exactly between the two names. The version from before is marked, and the new one is damaged:
# so it has to be the marked one that is there again.
$marked = Join-Path $app 'program\marked.txt'
Set-Content $marked 'the version from before'
Rename-Item (Join-Path $app 'program') 'program.old'
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9 -and (Test-Path $marked) -and !(Test-Path "$app\program.old")) 'the version from before is back after a power cut between the two names'
# It went off right after the change, and the new one is damaged.
Copy-Item -Recurse (Join-Path $app 'program') (Join-Path $app 'program.old')
Remove-Item $marked, (Join-Path $app 'program\python\Lib\site-packages\voice_broker\notify.py')
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9 -and (Test-Path $marked) -and !(Test-Path "$app\program.old")) 'a damaged new version never costs the good one from before'
# It went off right after the change, and the new one is fine.
Copy-Item -Recurse (Join-Path $app 'program') (Join-Path $app 'program.old')
Remove-Item (Join-Path $app 'program.old\python\python.exe'), $marked
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9 -and (Test-Path $python) -and !(Test-Path $marked) -and !(Test-Path "$app\program.old")) 'and what was left of cleaning up goes'
# It went off while it was being removed, and somebody wants it again.
Rename-Item (Join-Path $app 'program') 'program.gone'
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9 -and (Test-Path $python) -and !(Test-Path "$app\program.gone")) 'a removal that was cut off can be undone by installing'
# Windows doesn't give the folder its name back after the look whether anything runs. This installer also believes that
# Voice Broker ran before. There is nothing to open then, so nobody may be told to open it.
Assert ((Install (Join-Path $Trials 'trial-stays.exe')) -eq 7 -and !(Test-Path (Join-Path $app 'program')) -and (Test-Path "$app\program.old")) 'an update stops when the folder does not get its name back'
$said = Get-Content (Join-Path $env:TEMP 'setup.log') -Raw
Assert ($said -like '*did not give the folder of Voice Broker its name back*' -and $said -notlike '*did not start again*') 'and says that, and nothing about opening it'
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9 -and (Test-Path $python) -and !(Test-Path "$app\program.old")) 'the next run puts it back'
# A checker that is itself damaged doesn't get to say that all is well.
Copy-Item -Recurse (Join-Path $app 'program') (Join-Path $app 'program.old')
Set-Content (Join-Path $app 'program.old\marked.txt') 'the version from before'
Set-Content (Join-Path $app 'program\check.py') $null
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9 -and (Test-Path $marked)) 'a damaged checker is noticed'
Remove-Item $marked
Rename-Item (Join-Path $app 'program') 'program.old'
Assert ((Install) -eq 0 -and (Test-Path $python) -and !(Test-Path "$app\program.old")) 'the next run repairs what a power cut left between the two names'

# Somebody's file with the name of one of our folders.
Set-Content (Join-Path $app 'program.old') 'mine'
Assert ((Install) -ne 0 -and (Get-Content (Join-Path $app 'program.old')) -eq 'mine' -and (Test-Path $python)) 'a file in the way is named, not deleted'
Remove-Item (Join-Path $app 'program.old')
Assert ((Remove) -eq 0) 'removing says that it worked'
Assert (Test-Gone) 'and nothing of the program is left'

Assert ((Install) -eq 0) 'installs without showing anything'
Assert ((Test-Path $python) -and (Test-Path $icon)) 'the program and its icon in the Start menu are there'
Assert (!(Test-Path (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Voice Broker.lnk'))) 'no icon on the desktop unless chosen'
Assert (!(Running) -and !(Entry) -and !(Test-Path $settings)) 'nothing runs, nothing starts by itself, no settings yet'
$listed = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1'
Assert ($listed.DisplayName -eq 'Voice Broker' -and $listed.DisplayVersion -match '^\d+\.\d+\.\d+\.\d+$') "Windows lists it as $($listed.DisplayName) $($listed.DisplayVersion)"

& $python -I -c "import voice_broker.server, voice_broker.dashboard, voice_broker.mcp_adapter, win32api, webauthn, segno, ssl, sqlite3"
Assert ($LASTEXITCODE -eq 0) 'every part loads with the Python it brings'
Push-Location $env:TEMP
& $python -I -c "import sys, _ssl, _sqlite3, win32api, pywintypes, pydantic_core, cbor2, voice_broker as v; bad=[m for m,x in list(sys.modules.items()) if getattr(x,'__file__',None) and not x.__file__.lower().startswith(sys.prefix.lower())]; print(bad); sys.exit(bool(bad))"
$inside = $LASTEXITCODE
Pop-Location
Assert ($inside -eq 0) 'and none of them comes from anywhere else'
& $python -I -c "import sys; from voice_broker import dashboard as d; sys.exit(not (d.installed() and d.older()))"
Assert ($LASTEXITCODE -eq 0) 'it knows that it was installed, and sees the older installation'
& $python -I -m voice_broker.desktop init
Assert ($LASTEXITCODE -eq 0) 'makes a private profile'
& $python -I -c "from voice_broker import workflow as w, desktop as d; r=d.location(); w.save_private(r/'workflow.json', dict(w.load(r), window=10))"
New-Item -ItemType Directory -Force (Join-Path $settings 'managed') | Out-Null
Set-Content (Join-Path $settings 'managed\keep.txt') 'mine'
# What nothing here changes while the broker runs, byte for byte.
function Kept { (Get-FileHash (Join-Path $settings 'desktop.json'), (Join-Path $settings 'workflow.json'), (Join-Path $settings 'managed\keep.txt')).Hash -join ' ' }
$before = Kept

Start-Process $pythonw -ArgumentList '-I -m voice_broker.desktop serve'
Assert (Wait-For { Test-Broker }) 'the broker runs and answers'
& $python -I -c "from voice_broker import autostart as a, desktop as d; a.switch(True, d.location())"
Assert ((Entry) -eq "`"$pythonw`" -I -m voice_broker.desktop serve") 'start with Windows can be switched on'

# An assistant that is connected keeps files of the program open.
$info = New-Object Diagnostics.ProcessStartInfo $python, '-I -m voice_broker.desktop mcp'
$info.UseShellExecute = $false; $info.RedirectStandardInput = $true; $info.RedirectStandardOutput = $true
$assistant = [Diagnostics.Process]::Start($info)
$assistant.StandardInput.WriteLine('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"try","version":"1"}}}')
$answer = $assistant.StandardOutput.ReadLineAsync()
Assert ($answer.Wait(40000) -and $answer.Result -match '"serverInfo"') 'an assistant gets an answer'

# While an agent works, nothing may be replaced or removed.
$turn = Start-Process $python -ArgumentList '-I', '-c', "`"import time; from pathlib import Path; from voice_broker.workers import managed_sessions as m; m.STATE=Path(r'$settings')/'managed'; m.STATE.mkdir(exist_ok=True); c=m.lease('try'); c.__enter__(); time.sleep(600)`"" -PassThru -WindowStyle Hidden
Assert (Wait-For { Test-Path (Join-Path $settings 'managed\turn-try.lock') }) 'an agent works'
Start-Sleep 1
Assert ((Install) -ne 0) 'an update refuses while an agent works'
Assert ((Test-Broker) -and !$turn.HasExited -and !$assistant.HasExited) 'and leaves everything running'
Stop-Process -Id $turn.Id
Start-Sleep 1

# An update that breaks off halfway must leave the old program as it was.
$before_one = Join-Path $app 'program\before.txt'
Set-Content $before_one 'the version from before'
Assert ((Install (Join-Path $Trials 'trial-halfway.exe')) -ne 0) 'an update that breaks off says so'
function Test-Untouched { ((Kept) -eq $before) -and (Test-Path $before_one) -and !(Test-Path (Join-Path $app 'program.new')) -and !(Test-Path (Join-Path $app 'program.old')) }
Assert (Test-Untouched) 'the old program was never away'
Assert (Wait-For { Test-Broker }) 'and it runs again'
Assert (Test-Path $icon) 'with its icon'

# A new version that can't even load must not stay.
Assert ((Install (Join-Path $Trials 'trial-broken.exe')) -eq 9) 'an update with a damaged program says so'
Assert (Test-Untouched) 'and the old program is back in its place'
Assert (Wait-For { Test-Broker }) 'and runs again'

# The computer goes off while the files are being copied.
$p = Start-Process $Setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru
Assert (Wait-For { Test-Path (Join-Path $app 'program.new\python') } 60) 'an update is copying'
Get-Process | Where-Object { $_.Name -like 'VoiceBroker-*' } | Stop-Process -Force
Start-Sleep 2
Assert (Test-Path $before_one) 'cut off in the middle, the old program is still in its place'
Start-Process $pythonw -ArgumentList '-I -m voice_broker.desktop serve'
Assert (Wait-For { Test-Broker }) 'and starts'

# A second Voice Broker with settings of its own.
$second = Join-Path $env:TEMP 'second'
& $python -I -m voice_broker.desktop --profile $second init
Start-Process $pythonw -ArgumentList "-I -m voice_broker.desktop --profile `"$second`" serve"
Assert (Wait-For { Test-Broker '--profile', $second }) 'a second one with other settings runs'
Assert ((Install) -ne 0) 'an update refuses while it does'
Assert ((Test-Path $before_one) -and (Wait-For { Test-Broker })) 'and the first one still answers'
& $python -I -m voice_broker.desktop --profile $second stop
Assert (Wait-For { @(Running | Where-Object { $_.CommandLine -like '*second*' }).Count -eq 0 }) 'the second one has ended'

# Settings from an earlier version, with a phone and a readable access token. They have to go on working, encrypted.
$phone = Join-Path $env:TEMP "phone-$PID\profile"
$file = Join-Path $phone 'ntfy-token'
& $python -I -m voice_broker.desktop --profile $phone init
Assert ($LASTEXITCODE -eq 0) 'makes settings for a phone'
& $python -I -c "import json, sys; from pathlib import Path; r = Path(sys.argv[1]); w = r.parent / 'project'; (w / '.git').mkdir(parents=True); t = dict(git=sys.executable, codex=sys.executable); p = dict(approval='https://phone.example.org', ntfy='https://notify.example.org', topic='sample'); (r / 'desktop.json').write_text(json.dumps(dict(format=1, tools=t, workspace=w.as_posix(), path=[], phone=p))); (r / 'ntfy-token').write_text('tk_made-up-for-tests')" $phone
Assert ($LASTEXITCODE -eq 0 -and (Get-Content $file -Raw) -eq 'tk_made-up-for-tests') 'settings with a readable access token'
Start-Process $pythonw -ArgumentList "-I -m voice_broker.desktop --profile `"$phone`" serve"
$answers = Wait-For { Test-Broker '--profile', $phone }
if (!$answers) { Get-Content (Join-Path $phone 'broker.log') | Out-Host }
Assert $answers 'a broker with these settings runs'
$raw = Get-Content $file -Raw
Assert ($raw -like 'windows-dpapi-1:*' -and $raw -notlike '*tk_made*') 'and Windows has encrypted the token'
& $python -I -c "import sys; from pathlib import Path; from voice_broker import sealed; sys.exit(sealed.read(Path(sys.argv[1])) != 'tk_made-up-for-tests')" $file
Assert ($LASTEXITCODE -eq 0) 'which this account can still use'
Add-Type -AssemblyName System.Security
$plain = [Security.Cryptography.ProtectedData]::Unprotect([Convert]::FromBase64String($raw.Trim().Substring(16)), $null, 'CurrentUser')
Assert ([Text.Encoding]::UTF8.GetString($plain) -eq 'tk_made-up-for-tests') 'and .NET opens it the same way'
Copy-Item $file (Join-Path $Trials 'encrypted.txt')      # try.ps1 looks whether another account can open it
& $python -I -m voice_broker.desktop --profile $phone stop
Assert (Wait-For { @(Running | Where-Object { $_.CommandLine -like "*phone-$PID*" }).Count -eq 0 }) 'that one has ended'

# When the program can't say how it is, its broker is not simply ended.
$twin = Join-Path $settings 'twin.json'
New-Item -ItemType HardLink -Path $twin -Target (Join-Path $settings 'desktop.json') | Out-Null
Assert ((Install) -ne 0) 'an update refuses when the settings folder makes the question impossible'
Remove-Item $twin
Assert (Wait-For { Test-Broker }) 'and the broker still runs'

$assistant = [Diagnostics.Process]::Start($info)
Start-Sleep 2

Assert ((Install -More '/TASKS=desktopicon') -eq 0) 'an update over the running version works'
Assert (!(Test-Path $before_one) -and !(Test-Path (Join-Path $app 'program.old')) -and !(Test-Path (Join-Path $app 'program.new'))) 'nothing of the old program is left'
Assert (Wait-For { Test-Broker }) 'the broker runs again afterwards'
Assert ($assistant.WaitForExit(5000)) 'the old connection of the assistant is closed'
Assert ((Kept) -eq $before) 'the settings are the same'
Assert ((Entry) -eq "`"$pythonw`" -I -m voice_broker.desktop serve") 'start with Windows stays exactly as it was'

# Somebody puts an icon of their own in the place of ours.
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Voice Broker.lnk'
Assert (Test-Path $desktop) 'the icon on the desktop is there when chosen'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($desktop)
$link.TargetPath = "$env:SystemRoot\System32\notepad.exe"; $link.Arguments = ''; $link.Save()

Assert ((Remove) -eq 0) 'removing works while everything of ours runs'
Assert (Test-Gone) 'removing takes the whole program folder away'
Assert (!(Test-Path $icon) -and !(Entry) -and !(Running)) 'and the icon, the start entry and everything that ran'
Assert ((Kept) -eq $before) 'the settings stay'
Assert (Test-Path $desktop) 'an icon that somebody replaced stays'
Remove-Item $desktop
Assert ((Get-Content (Join-Path $old 'mine.txt')) -eq 'from the source code') 'the older installation was never touched'
Remove-Item -Recurse $old       # made up above; the next part of the trial installs a real one
Remove-Item -Recurse $settings
'ALL DONE'
