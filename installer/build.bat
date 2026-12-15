@echo off
rem Builds installer\Output\Tabber-Setup-<version>.exe.   Usage: installer\build.bat 0.1.0
setlocal
cd /d "%~dp0"
set "VERSION=%~1"
if "%VERSION%"=="" set "VERSION=0.1.0"
set "ISCC="
for %%P in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%P set "ISCC=%%~P"
if not defined ISCC (
  echo Inno Setup 6 is not installed. Install it with:  winget install JRSoftware.InnoSetup
  exit /b 1
)
"%ISCC%" /DAppVersion=%VERSION% tabber.iss
