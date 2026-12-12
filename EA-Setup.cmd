@echo off
rem EA one-file installer / updater. Double-click to install or update.
rem Downloads the latest installer script from GitHub (main); falls back to a local copy.
setlocal
title EA Setup
set "LOCALPS1=%~dp0installer\install.ps1"
set "TMPPS1=%TEMP%\ea-install.ps1"

powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; try { Invoke-WebRequest -UseBasicParsing 'https://raw.githubusercontent.com/66050275-pun/EA/main/installer/install.ps1' -OutFile $env:TMPPS1; Invoke-WebRequest -UseBasicParsing 'https://raw.githubusercontent.com/66050275-pun/EA/main/installer/common.ps1' -OutFile (Join-Path $env:TEMP 'common.ps1'); exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%TMPPS1%" %*
) else (
  if exist "%LOCALPS1%" (
    echo Could not download the latest installer, using the local copy.
    powershell -NoProfile -ExecutionPolicy Bypass -File "%LOCALPS1%" %*
  ) else (
    echo Could not download the installer. Check the internet connection and try again.
  )
)
echo.
pause
