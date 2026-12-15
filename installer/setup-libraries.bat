@echo off
setlocal
cd /d "%~dp0"
title Installing Tabber
echo.
echo  Installing Python and the libraries Tabber needs.
echo  This downloads several GB the first time. Leave this window open.
echo.

rem Everything stays inside this folder, so uninstalling removes it all. Nothing is added to PATH.
set "UV_UNMANAGED_INSTALL=%~dp0uv"
set "UV_PYTHON_INSTALL_DIR=%~dp0python"
set "UV_CACHE_DIR=%~dp0uv-cache"
set "UV_PYTHON_PREFERENCE=only-managed"

if exist "%~dp0uv\uv.exe" goto haveuv
echo  Step 1 of 3: getting uv, the installer Tabber uses...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
if not exist "%~dp0uv\uv.exe" goto nouv
:haveuv
set "UV=%~dp0uv\uv.exe"

if exist ".venv\Scripts\python.exe" goto havevenv
echo.
echo  Step 2 of 3: getting Python...
"%UV%" venv -p 3.11 .venv
if errorlevel 1 goto failed
:havevenv

echo.
echo  Step 3 of 3: installing the libraries...
"%UV%" pip install -p ".venv\Scripts\python.exe" -r requirements.txt
if errorlevel 1 goto failed

rem the download cache is several GB and not needed once everything is installed
"%UV%" cache clean >nul 2>&1
rmdir /s /q "%~dp0uv-cache" >nul 2>&1
echo.
echo  Done.
exit /b 0

:nouv
echo.
echo  Could not download uv. Check your internet connection.
goto failed

:failed
echo.
echo  Setup did not finish. Check your internet connection and open Tabber again to retry.
echo  This window closes in 20 seconds.
timeout /t 20 >nul
exit /b 1
