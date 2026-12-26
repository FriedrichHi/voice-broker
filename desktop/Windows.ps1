# Run from the extracted source tree as your normal user. Never changes execution policy.
[CmdletBinding()]
param([ValidateSet('open','install','start','login','unlogin','settings','doctor','clients','stop','enable','remove-icons')]
      [string]$Action = 'install')
$ErrorActionPreference = 'Stop'
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
if ([Security.Principal.WindowsPrincipal]::new($user).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Use an ordinary, non-elevated terminal.'
}
$base = Join-Path $env:LOCALAPPDATA 'VoiceBrokerRuntime'
$profilePath = Join-Path $env:LOCALAPPDATA 'VoiceBroker'
$python = Join-Path $base 'Scripts\python.exe'
$pythonw = Join-Path $base 'Scripts\pythonw.exe'
$taskName = 'VoiceBroker-' + $user.User.Value
$taskArgs = '-I -m voice_broker.desktop serve'
$openArgs = '-I -m voice_broker.desktop open'
function Invoke-DesktopCommand([string]$verb) {
    # During a click installation this text goes into a pipe that nobody reads, and the old code page can't say every name.
    $text = if ($Action -eq 'install') { @('-X', 'utf8') } else { @() }
    & $python -I @text -m voice_broker.desktop $verb
    if ($LASTEXITCODE -ne 0) { throw "Voice Broker $verb failed." }
}
function Test-Python([string[]]$Arguments) {
    if (!(Test-Path -LiteralPath $python)) { return $false }
    # Windows PowerShell turns a program's error text into an error of its own. Only the exit code counts here.
    $ErrorActionPreference = 'Continue'
    & $python -I @Arguments 2>$null | Out-Null
    return $LASTEXITCODE -eq 0
}
# Asks once, with tick boxes, where the icon goes. Returns 'Desktop', 'Programs', both or nothing.
function Read-Places {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    [Windows.Forms.Application]::EnableVisualStyles()
    $form = New-Object Windows.Forms.Form
    $form.Text = 'Voice Broker'
    $form.Font = New-Object Drawing.Font 'Segoe UI', 11
    $form.StartPosition = 'CenterScreen'
    $form.FormBorderStyle = 'FixedDialog'
    $form.MaximizeBox = $false
    $form.MinimizeBox = $false
    $form.TopMost = $true
    $form.AutoSize = $true
    $form.AutoSizeMode = 'GrowAndShrink'
    $rows = New-Object Windows.Forms.FlowLayoutPanel
    $rows.FlowDirection = 'TopDown'
    $rows.WrapContents = $false
    $rows.AutoSize = $true
    $rows.Padding = New-Object Windows.Forms.Padding 16
    $question = New-Object Windows.Forms.Label
    $question.Text = 'Where do you want an icon?'
    $question.AutoSize = $true
    $rows.Controls.Add($question)
    $boxes = @{}
    foreach ($choice in @('Desktop', 'On the desktop'), @('Programs', 'In the Start menu')) {
        $box = New-Object Windows.Forms.CheckBox
        $box.Text = $choice[1]
        $box.Checked = $true
        $box.AutoSize = $true
        $rows.Controls.Add($box)
        $boxes[$choice[0]] = $box
    }
    $button = New-Object Windows.Forms.Button
    $button.Text = 'OK'
    $button.DialogResult = 'OK'
    $button.AutoSize = $true
    $rows.Controls.Add($button)
    $form.AcceptButton = $button
    $form.Controls.Add($rows)
    $pressed = [string]$form.ShowDialog()
    $form.Dispose()
    if ($pressed -eq 'OK') { foreach ($place in 'Desktop', 'Programs') { if ($boxes[$place].Checked) { $place } } }
}
function Get-IconFile([string]$Place) {
    $folder = [Environment]::GetFolderPath($Place)
    if ($folder) { return Join-Path $folder 'Voice Broker.lnk' }
}
# Whether this is an icon we made. Somebody else's file of the same name is never used, changed or removed.
function Test-OwnIcon([string]$File) {
    if (!$File -or !(Test-Path -LiteralPath $File)) { return $false }
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($File)
    return $link.TargetPath -eq $pythonw -and $link.Arguments -eq $openArgs
}
# Says whether there is an icon now. One place that fails, such as a desktop in OneDrive, does not stop the other.
function Add-Icon {
    # First the picture: after an update the icon may still be there, but not what it shows.
    $picture = Join-Path $base 'voice-broker.ico'
    if (!(Test-Path -LiteralPath $picture)) {
        & $python -I -m voice_broker.desktop icon $picture
        if ($LASTEXITCODE -ne 0) { throw 'Cannot draw the icon.' }
    }
    foreach ($place in 'Desktop', 'Programs') {
        if (Test-OwnIcon (Get-IconFile $place)) { return $true }
    }
    $wanted = @(Read-Places)
    if (!$wanted) { return $false }
    $there = $false
    $shell = New-Object -ComObject WScript.Shell
    foreach ($place in $wanted) {
        $file = Get-IconFile $place
        if (!$file) { continue }
        if (Test-Path -LiteralPath $file) { Write-Host "Left alone, not ours: $file"; continue }
        try {
            $link = $shell.CreateShortcut($file)
            $link.TargetPath = $pythonw
            $link.Arguments = $openArgs
            $link.WorkingDirectory = $base
            $link.IconLocation = "$picture,0"
            $link.Description = 'Is it running, stop and start it, and its settings'
            $link.Save()
            $there = $true
            Write-Host "Added an icon: $file"
        } catch { Write-Host "No icon in ${place}: $($_.Exception.Message)" }
    }
    return $there
}
switch ($Action) {
    'open' {
        # An older version, or an installation that broke off, does not know what the icon runs.
        if (!(Test-Python '-c', 'from voice_broker.desktop import open_app')) {
            Write-Host 'Installing Voice Broker for your user. This takes about a minute.'
            if (Test-Python '-m', 'pip', '--version') {
                & $python -I -m pip install --disable-pip-version-check (Split-Path -Parent $PSScriptRoot)
                if ($LASTEXITCODE -ne 0) { throw 'Installation failed. Check your internet connection and try again.' }
            } elseif (Test-Path -LiteralPath $base) {
                throw "An earlier installation did not finish. Delete this folder, then start again: $base  Your settings are in another folder and stay: $profilePath"
            } else {
                & $PSCommandPath install | Out-Null
            }
        }
        $icon = $false
        try { $icon = Add-Icon } catch { Write-Host "No icon this time: $($_.Exception.Message)" }
        Start-Process -FilePath $pythonw -ArgumentList $openArgs -WorkingDirectory $base
        if ($icon) { Write-Host 'Voice Broker opens in your browser. Next time use its icon.' }
        else { Write-Host 'Voice Broker opens in your browser. Next time double-click this file again.' }
    }
    'install' {
        if (Test-Path -LiteralPath $base) { throw 'Existing runtime. No changes made.' }
        # Select an existing Python 3 installation before creating any files.
        $previousAuto = $env:PYTHON_MANAGER_AUTOMATIC_INSTALL
        try {
            $env:PYTHON_MANAGER_AUTOMATIC_INSTALL = 'false'
            $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if (!$launcher) { throw 'Install Python 3.13 or newer with the Python launcher, from https://www.python.org/downloads/' }
            # Only the exit code is read: a path with an accent in it would not survive the way through the console.
            & $launcher.Source -3 -I -c "import sys; sys.exit(sys.version_info < (3, 13))"
            if ($LASTEXITCODE -ne 0) {
                throw 'Select Python 3.13 or newer as the Python 3 runtime.'
            }
            & $launcher.Source -3 -I -m venv $base
            if ($LASTEXITCODE -ne 0) { throw 'Cannot create the Python virtual environment.' }
        } finally {
            $env:PYTHON_MANAGER_AUTOMATIC_INSTALL = $previousAuto
        }
        & $python -I -m pip install --disable-pip-version-check (Split-Path -Parent $PSScriptRoot)
        if ($LASTEXITCODE -ne 0) { throw 'Installation failed. No login task was registered.' }
        if (!(Test-Path -LiteralPath $profilePath)) { Invoke-DesktopCommand 'init' }
        Invoke-DesktopCommand 'clients'
        Write-Host "Open setup with .\desktop\Windows.ps1 settings"
    }
    'start' { Invoke-DesktopCommand 'serve' }
    'remove-icons' {
        foreach ($place in 'Desktop', 'Programs') {
            $file = Get-IconFile $place
            if (Test-OwnIcon $file) { Remove-Item -LiteralPath $file }
        }
        Write-Host 'The icons are removed. Voice Broker itself is still installed.'
    }
    'login' {
        if (!(Test-Path -LiteralPath $pythonw -PathType Leaf)) { throw 'Install the runtime first.' }
        # Register without -Force. A pre-existing task must never be replaced.
        $run = New-ScheduledTaskAction -Execute $pythonw -Argument $taskArgs -WorkingDirectory $base
        $logon = New-ScheduledTaskTrigger -AtLogOn -User $user.Name
        $who = New-ScheduledTaskPrincipal -UserId $user.Name -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $run -Trigger $logon -Principal $who -Settings $settings | Out-Null
        Write-Host 'Starts at the next sign-in.'
    }
    'unlogin' {
        $task = Get-ScheduledTask -TaskName $taskName -TaskPath '\'
        if ($task.Actions.Count -ne 1 -or $task.Actions[0].Execute -ne $pythonw -or $task.Actions[0].Arguments -cne $taskArgs) {
            throw 'Unexpected task contents. Left unchanged.'
        }
        Unregister-ScheduledTask -TaskName $taskName -TaskPath '\' -Confirm:$false
    }
    default { Invoke-DesktopCommand $Action }
}
