@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -File "%~dp0launcher.ps1" -FeedRoot "%~dp0." %*
if errorlevel 1 pause
