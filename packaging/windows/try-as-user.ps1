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
    $p = Start-Process (Join-Path $app 'unins000.exe') -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru
    Wait-Only $p | Out-Null
}
function Running { @(Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like "$app\*" }) }
function Wait-For([scriptblock]$Test, [int]$Seconds = 40) {
    for ($i = 0; $i -lt $Seconds * 2; $i++) { if (& $Test) { return $true }; Start-Sleep -Milliseconds 500 }
    return $false
}
function Test-Broker {
    $ErrorActionPreference = 'Continue'
    & $python -I -m voice_broker.desktop doctor 2>$null | Out-Null
    return $LASTEXITCODE -eq 0
}
function Entry { (Get-ItemProperty -Path $run -ErrorAction SilentlyContinue).VoiceBroker }

$me = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
Assert (!$me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) 'this is an ordinary user'
New-Item -ItemType Directory -Path $old | Out-Null
Set-Content (Join-Path $old 'mine.txt') 'from the source code'

# A folder with somebody's files in it, given by hand.
$foreign = Join-Path $env:TEMP 'mine'
foreach ($name in 'python', 'program') {
    New-Item -ItemType Directory -Path (Join-Path $foreign $name) | Out-Null
    Set-Content (Join-Path $foreign "$name\keep.txt") 'mine'
}
Assert ((Install -More "/DIR=`"$foreign`"") -ne 0) 'refuses a folder that holds other files'
Assert (@(Get-ChildItem $foreign -Recurse -File).Count -eq 2) 'and leaves those files alone'

# When Windows does not say which programs run, an agent could be working.
$blind = Join-Path $Trials 'trial-blind.exe'
Assert ((Install $blind) -eq 0) 'a first installation needs no look at running programs'
Assert ((Install $blind) -ne 0) 'an update that cannot look refuses'
Remove
Start-Sleep 5
Assert (Test-Path $python) 'and so does removing'
Assert ((Install) -eq 0) 'the real installer goes over it'
Remove
Assert (Wait-For { !(Test-Path $app) }) 'and can be removed'

# An agent that begins after the first look, and before anything is removed.
Assert ((Install (Join-Path $Trials 'trial-late.exe')) -eq 0) 'installs once more'
Remove
Start-Sleep 5
$uninstall = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1'
& $python -I -c "import voice_broker.server, mcp, webauthn"
Assert ($LASTEXITCODE -eq 0 -and (Test-Path $icon) -and (Test-Path $uninstall)) 'removing stops when an agent begins late, and everything is still there'
Assert ((Install) -eq 0) 'the real installer goes over it again'
Remove
Assert (Wait-For { !(Test-Path $app) }) 'and can be removed again'

Assert ((Install) -eq 0) 'installs without showing anything'
Assert ((Test-Path $python) -and (Test-Path $icon)) 'the program and its icon in the Start menu are there'
Assert (!(Test-Path (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Voice Broker.lnk'))) 'no icon on the desktop unless chosen'
Assert (!(Running) -and !(Entry) -and !(Test-Path $settings)) 'nothing runs, nothing starts by itself, no settings yet'
$listed = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1'
Assert ($listed.DisplayName -eq 'Voice Broker' -and $listed.DisplayVersion -match '^\d+\.\d+\.\d+\.\d+$') "Windows lists it as $($listed.DisplayName) $($listed.DisplayVersion)"

& $python -I -c "import voice_broker.server, voice_broker.dashboard, voice_broker.mcp_adapter, win32api, webauthn, segno, ssl, sqlite3"
Assert ($LASTEXITCODE -eq 0) 'every part loads with the Python it brings'
& $python -I -c "import sys; from voice_broker import dashboard as d; sys.exit(not (d.installed() and d.older()))"
Assert ($LASTEXITCODE -eq 0) 'it knows that it was installed, and sees the older installation'
& $python -I -m voice_broker.desktop init
Assert ($LASTEXITCODE -eq 0) 'makes a private profile'
$before = (Get-FileHash (Join-Path $settings 'desktop.json')).Hash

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
New-Item -ItemType Directory (Join-Path $app 'program.old') | Out-Null
Set-Content (Join-Path $app 'program.old\half.txt') 'the rest of an even older one'
Assert ((Install (Join-Path $Trials 'trial-halfway.exe')) -ne 0) 'an update that breaks off says so'
Assert ((Test-Path $before_one) -and !(Test-Path (Join-Path $app 'program.before')) -and !(Test-Path (Join-Path $app 'program.old'))) 'the old program is back in its place'
Assert (Wait-For { Test-Broker }) 'and it runs again'
Assert (Test-Path $icon) 'with its icon'
$assistant = [Diagnostics.Process]::Start($info)
Start-Sleep 2

Assert ((Install -More '/TASKS=desktopicon') -eq 0) 'an update over the running version works'
Assert (!(Test-Path $before_one) -and !(Test-Path (Join-Path $app 'program.before'))) 'nothing of the old program is left'
Assert (Wait-For { Test-Broker }) 'the broker runs again afterwards'
Assert ($assistant.WaitForExit(5000)) 'the old connection of the assistant is closed'
Assert ((Get-FileHash (Join-Path $settings 'desktop.json')).Hash -eq $before) 'the settings are the same'
Assert ([bool](Entry)) 'start with Windows stays on'

# Somebody puts an icon of their own in the place of ours.
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Voice Broker.lnk'
Assert (Test-Path $desktop) 'the icon on the desktop is there when chosen'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($desktop)
$link.TargetPath = "$env:SystemRoot\System32\notepad.exe"; $link.Arguments = ''; $link.Save()

Remove
Assert (Wait-For { !(Test-Path $app) }) 'removing takes the whole program folder away'
Assert (!(Test-Path $icon) -and !(Entry) -and !(Running)) 'and the icon, the start entry and everything that ran'
Assert ((Get-FileHash (Join-Path $settings 'desktop.json')).Hash -eq $before) 'the settings stay'
Assert (Test-Path $desktop) 'an icon that somebody replaced stays'
Remove-Item $desktop
Assert ((Get-Content (Join-Path $old 'mine.txt')) -eq 'from the source code') 'the older installation was never touched'
Remove-Item -Recurse $old       # made up above; the next part of the trial installs a real one
Remove-Item -Recurse $settings
'ALL DONE'
