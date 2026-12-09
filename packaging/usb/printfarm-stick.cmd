@echo off
rem printfarm-stick for Windows, to double-click in Explorer (docs/operations/install-usb.md). It runs
rem printfarm-stick.ps1 from the same folder with the execution policy bypassed for this one process only, and
rem keeps the window open at the end. The first time, Windows may warn: choose "More info", then "Run anyway".
if not exist "%~dp0printfarm-stick.ps1" (
  echo printfarm-stick.ps1 is not next to this file. Extract the zip first: right-click it, choose
  echo "Extract All", and double-click printfarm-stick.cmd in the folder that opens.
  echo.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0printfarm-stick.ps1"
echo.
pause
