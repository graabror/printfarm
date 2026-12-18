@echo off
rem printfarm-install-windows.cmd: installs printfarm in Docker Desktop on this PC, from the USB stick it is on, with
rem no internet (docs/operations/install-usb.md, "Install from the stick on a Mac or Windows PC"). printfarm-stick puts it on the stick for a
rem Mac or a Windows PC. Double-click it in File Explorer. Docker Desktop must be installed and running. It runs
rem install-docker.ps1 from the newest printfarm folder on the stick, with the execution policy bypassed for this one
rem process only, and keeps the window open at the end.
setlocal
set "B="
rem The newest printfarm folder by version, not by name: 1.0.22 comes after 1.0.9 (Kvalitet N1). printfarm-stick
rem moves older ones to old\, but one it could not move may still be here.
rem The stick's folder goes to PowerShell in PFDIR, so a stick name with an apostrophe cannot break the command.
set "PFDIR=%~dp0."
for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "Get-ChildItem -LiteralPath $env:PFDIR -Directory -Filter 'printfarm-docker-*' | Sort-Object { $v = [regex]::Match($_.Name, '\d+(\.\d+)+').Value; if ($v) { [version]$v } else { [version]'0.0' } } | Select-Object -Last 1 -ExpandProperty FullName"`) do set "B=%%D"
if not defined B goto missing
if not exist "%B%\install-docker.ps1" goto missing
set "PRINTFARM_INSTALL_FROM=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%B%\install-docker.ps1"
echo.
pause
exit /b
:missing
echo The printfarm files are not on this USB stick. Make it again with printfarm-stick, for a Mac or a Windows PC.
echo.
pause
exit /b 1
