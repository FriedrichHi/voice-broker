# For GitHub's Windows machine only. It runs as administrator, and Voice Broker refuses that on purpose, so this
# makes an ordinary user, lets it try the installer, then clicks through the installer's pages and takes pictures.
param([Parameter(Mandatory)][string]$Setup, [Parameter(Mandatory)][string]$Trials, [Parameter(Mandatory)][string]$Pictures)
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
Copy-Item (Join-Path $Trials 'trial-*.exe') $shared
Copy-Item $Setup, (Join-Path $PSScriptRoot 'try-as-user.ps1') $shared
$setupThere = Join-Path $shared (Split-Path -Leaf $Setup)
icacls $shared /grant 'person:(OI)(CI)M' | Out-Null

# -- what it does ---------------------------------------------------------------------------------
$out = Join-Path $shared 'result.txt'
$p = Start-Process powershell.exe -Credential $who -LoadUserProfile -WorkingDirectory $shared -PassThru -WindowStyle Hidden `
    -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File try-as-user.ps1 -Setup `"$setupThere`" -Trials `"$shared`"" -RedirectStandardOutput $out -RedirectStandardError "$out.err"
if (!$p.WaitForExit(900000)) { Write-Host 'The trial is stuck. This is how far it got:' }
Get-Content $out, "$out.err"
if ((Get-Content $out -Tail 1) -ne 'ALL DONE') { throw 'The trial did not get to its end.' }

# -- the access token that Windows encrypted for that user ----------------------------------------------
Add-Type -AssemblyName System.Security
$closed = [Convert]::FromBase64String((Get-Content (Join-Path $shared 'encrypted.txt') -Raw).Trim().Substring(16))
$open = $null
try { $open = [Security.Cryptography.ProtectedData]::Unprotect($closed, $null, 'CurrentUser') } catch {
    if ($_.Exception.GetBaseException() -isnot [Security.Cryptography.CryptographicException]) { throw }
    'ok    another account, even an administrator, cannot open the access token'
}
if ($open) { throw 'Another account could open the access token.' }

# -- the way from the source code: what the script says, also when it refuses --------------------------
$source = Join-Path $shared 'source'
New-Item -ItemType Directory -Path $source | Out-Null
git -C (Join-Path $PSScriptRoot '..\..') archive --format=zip -o "$shared\source.zip" HEAD
if ($LASTEXITCODE) { throw 'No archive of the source.' }
Expand-Archive "$shared\source.zip" $source
$words = Join-Path $Pictures 'source-script.txt'
"### as administrator" | Set-Content $words
$ErrorActionPreference = 'Continue'
cmd.exe /c "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$source\desktop\Windows.ps1`" open 2>&1" | Add-Content $words
$ErrorActionPreference = 'Stop'
foreach ($time in 'the first time', 'a second time') {
    Start-Process powershell.exe -Credential $who -LoadUserProfile -WorkingDirectory $source -Wait -WindowStyle Hidden `
        -ArgumentList '-NoProfile -ExecutionPolicy Bypass -File desktop\Windows.ps1 install' -RedirectStandardOutput "$out.s" -RedirectStandardError "$out.e"
    "### install, $time" | Add-Content $words
    Get-Content "$out.s", "$out.e" | Add-Content $words
}
Get-Content $words

# -- what it looks like ---------------------------------------------------------------------------
function Save-Picture([string]$Name) {
    $size = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $picture = New-Object Drawing.Bitmap $size.Width, $size.Height
    $canvas = [Drawing.Graphics]::FromImage($picture)
    $canvas.CopyFromScreen($size.Location, [Drawing.Point]::Empty, $size.Size)
    $picture.Save((Join-Path $Pictures "$Name.png"), [Drawing.Imaging.ImageFormat]::Png)
    $canvas.Dispose(); $picture.Dispose()
}
# A clean desktop, and a browser that doesn't introduce itself first.
New-Item -Force 'HKLM:\SOFTWARE\Policies\Microsoft\Edge' | New-ItemProperty -Name HideFirstRunExperience -Value 1 -PropertyType DWord -Force | Out-Null
(New-Object -ComObject Shell.Application).MinimizeAll()
$shell = New-Object -ComObject WScript.Shell
function Press([string]$Window, [string]$Keys, [int]$Seconds = 2) {
    if (!$shell.AppActivate($Window)) { throw "No window called $Window" }
    Start-Sleep -Milliseconds 400
    [Windows.Forms.SendKeys]::SendWait($Keys)
    Start-Sleep $Seconds
}
$title = 'Install Voice Broker'
$app = 'C:\Users\person\AppData\Local\Programs\Voice Broker'
function Start-AsPerson([string]$File, [string]$Arguments = '', [switch]$Wait) {
    $more = @{}
    if ($Arguments) { $more.ArgumentList = $Arguments }
    Start-Process $File -Credential $who -LoadUserProfile -WorkingDirectory $shared -Wait:$Wait @more
}
function Show-Installer([string]$Look) {
    Start-AsPerson $setupThere
    Start-Sleep 6
    Save-Picture "$Look-1-welcome"
    Press $title '{ENTER}'
    Save-Picture "$Look-2-icons"
    Press $title '{ENTER}'
    Save-Picture "$Look-3-summary"
    Press $title '{ENTER}' 1
    Save-Picture "$Look-4-installing"
    Start-Sleep 25
    Save-Picture "$Look-5-finished"
}
Show-Installer 'light'
Press $title '{ENTER}' 20
Save-Picture 'light-6-first-start'
if (!(Test-Path $app)) { throw 'Clicking through the pages installed nothing.' }
Start-AsPerson 'powershell.exe' '-NoProfile -Command "New-ItemProperty -Force HKCU:\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize -Name AppsUseLightTheme -Value 0 -PropertyType DWord"' -Wait
Show-Installer 'dark'                # the second time, so its summary says that a version is there already
Press $title ' {ENTER}'              # without opening it again
Start-AsPerson (Join-Path $app 'unins000.exe')
Start-Sleep 4
Save-Picture 'dark-7-remove'
Press 'Remove Voice Broker' '%y' 12
Save-Picture 'dark-8-removed'
Press 'Remove Voice Broker' '{ENTER}' 3
Save-Picture 'dark-9-settings-stay'
Press 'Voice Broker' '{ESC}' 2
if (Test-Path (Join-Path $app 'program')) { throw 'Clicking through the removal removed nothing.' }
exit 0
