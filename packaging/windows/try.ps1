# For GitHub's Windows machine only. It runs as administrator, and Voice Broker refuses that on purpose, so this
# makes an ordinary user, lets it try the installer, then clicks through the installer's pages and takes pictures.
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Pictures)
$ErrorActionPreference = 'Stop'
if (!$env:GITHUB_ACTIONS) { throw 'Only for GitHub: this adds a user and installs and removes Voice Broker.' }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

$bytes = New-Object byte[] 18
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$secret = ConvertTo-SecureString ('aA1!' + [Convert]::ToBase64String($bytes)) -AsPlainText -Force
New-LocalUser -Name 'person' -Password $secret -PasswordNeverExpires | Out-Null
Add-LocalGroupMember -SID 'S-1-5-32-545' -Member 'person'
$who = New-Object Management.Automation.PSCredential "$env:COMPUTERNAME\person", $secret

$shared = 'C:\Users\Public\try'
New-Item -ItemType Directory -Force -Path $shared, $Pictures | Out-Null
Copy-Item $Setup, (Join-Path $PSScriptRoot 'try-as-user.ps1') $shared
$setupThere = Join-Path $shared (Split-Path -Leaf $Setup)
icacls $shared /grant 'person:(OI)(CI)M' | Out-Null

# -- what it does ---------------------------------------------------------------------------------
$out = Join-Path $shared 'result.txt'
$p = Start-Process powershell.exe -Credential $who -LoadUserProfile -WorkingDirectory $shared -Wait -PassThru -WindowStyle Hidden `
    -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File try-as-user.ps1 -Setup `"$setupThere`"" -RedirectStandardOutput $out -RedirectStandardError "$out.err"
Get-Content $out, "$out.err"
if ((Get-Content $out -Tail 1) -ne 'ALL DONE') { throw 'The trial did not get to its end.' }

# -- what it looks like ---------------------------------------------------------------------------
function Save-Picture([string]$Name) {
    $size = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $picture = New-Object Drawing.Bitmap $size.Width, $size.Height
    $canvas = [Drawing.Graphics]::FromImage($picture)
    $canvas.CopyFromScreen($size.Location, [Drawing.Point]::Empty, $size.Size)
    $picture.Save((Join-Path $Pictures "$Name.png"), [Drawing.Imaging.ImageFormat]::Png)
    $canvas.Dispose(); $picture.Dispose()
}
$shell = New-Object -ComObject WScript.Shell
function Press([string]$Window, [string]$Keys, [int]$Seconds = 2) {
    if (!$shell.AppActivate($Window)) { Write-Host "No window called $Window" }
    Start-Sleep -Milliseconds 400
    [Windows.Forms.SendKeys]::SendWait($Keys)
    Start-Sleep $Seconds
}
$title = 'Install Voice Broker'
Start-Process $setupThere -Credential $who -LoadUserProfile -WorkingDirectory $shared
Start-Sleep 6
Save-Picture '1-welcome'
Press $title '{ENTER}'
Save-Picture '2-icons'
Press $title '{ENTER}'
Save-Picture '3-summary'
Press $title '{ENTER}' 1
Save-Picture '4-installing'
Start-Sleep 25
Save-Picture '5-finished'
Press $title '{ENTER}' 20
Save-Picture '6-first-start'
$app = 'C:\Users\person\AppData\Local\Programs\Voice Broker'
if (!(Test-Path $app)) { throw 'Clicking through the pages installed nothing.' }
Start-Process (Join-Path $app 'unins000.exe') -Credential $who -LoadUserProfile -WorkingDirectory $shared
Start-Sleep 4
Save-Picture '7-remove'
Press 'Remove Voice Broker' '%y' 12
Save-Picture '8-removed'
Press 'Remove Voice Broker' '{ENTER}' 3
Save-Picture '9-settings-stay'
