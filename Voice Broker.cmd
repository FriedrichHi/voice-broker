@echo off
rem Installs Voice Broker for your user if needed, adds an icon and opens it. Your PowerShell settings stay as they are:
rem the bypass counts for this one run of this one file.
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0desktop\Windows.ps1" open
pause
