# Run from the extracted source tree as your normal user. Never changes execution policy.
[CmdletBinding()]
param([ValidateSet('install','start','login','unlogin','settings','doctor','clients','stop','enable')]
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
function Invoke-DesktopCommand([string]$verb) {
    & $python -I -m voice_broker.desktop $verb
    if ($LASTEXITCODE -ne 0) { throw "Voice Broker $verb failed." }
}
switch ($Action) {
    'install' {
        if (Test-Path -LiteralPath $base) { throw 'Existing runtime. No changes made.' }
        # Select an existing Python 3 installation before creating any files.
        $previousAuto = $env:PYTHON_MANAGER_AUTOMATIC_INSTALL
        try {
            $env:PYTHON_MANAGER_AUTOMATIC_INSTALL = 'false'
            $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
            if (!$launcher) { throw 'Install Python 3.13 or newer with the Python launcher.' }
            $interpreter = & $launcher.Source -3 -I -c "import sys; print(sys.executable) if sys.version_info >= (3, 13) else sys.exit(1)"
            if ($LASTEXITCODE -ne 0 -or !$interpreter) {
                throw 'Select Python 3.13 or newer as the Python 3 runtime.'
            }
            & $interpreter -I -m venv $base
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
