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
function Remove { Wait-Only (# Somebody puts an icon of their own in the place of ours.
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
