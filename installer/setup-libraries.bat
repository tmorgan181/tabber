@echo off
setlocal
cd /d "%~dp0"
title Installing Tabber
del "%~dp0setup-done.flag" "%~dp0setup-failed.flag" >nul 2>&1
echo %date% %time% setup started >> "%~dp0setup.log"

rem Nothing to do if it was all installed before and the list of libraries has not changed.
if not exist ".venv\Scripts\pythonw.exe" goto start
if not exist libs.ok goto start
fc /b requirements.txt libs.ok >nul 2>&1
if errorlevel 1 goto start
echo.
echo  Python and the libraries are already installed.
echo %date% %time% already installed >> "%~dp0setup.log"
goto success

:start
echo.
echo  Installing Python and the libraries Tabber needs.
echo  This downloads several GB the first time. Leave this window open.
echo.

rem Everything stays inside this folder, so uninstalling removes it all. Nothing is added to PATH or the registry.
set "UV_UNMANAGED_INSTALL=%~dp0uv"
set "UV_PYTHON_INSTALL_DIR=%~dp0python"
set "UV_CACHE_DIR=%~dp0uv-cache"
set "UV_PYTHON_PREFERENCE=only-managed"
set "UV_PYTHON_INSTALL_BIN=0"
set "UV_PYTHON_INSTALL_REGISTRY=0"

if exist "%~dp0uv\uv.exe" goto haveuv
echo  Step 1 of 3: getting uv, the installer Tabber uses...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
echo %date% %time% uv download exit %errorlevel% >> "%~dp0setup.log"
if not exist "%~dp0uv\uv.exe" goto nouv
:haveuv
set "UV=%~dp0uv\uv.exe"

if exist ".venv\Scripts\python.exe" goto havevenv
echo.
echo  Step 2 of 3: getting Python...
"%UV%" venv -p 3.11 .venv
set "RC=%errorlevel%"
echo %date% %time% venv exit %RC% >> "%~dp0setup.log"
if not "%RC%"=="0" goto failed
:havevenv

echo.
echo  Step 3 of 3: installing the libraries...
"%UV%" pip install -p ".venv\Scripts\python.exe" -r requirements.txt --override overrides.txt
set "RC=%errorlevel%"
echo %date% %time% pip install exit %RC% >> "%~dp0setup.log"
if not "%RC%"=="0" goto failed

rem an older install may still have TensorFlow in it: it is no longer used, so take it out
"%UV%" pip uninstall -p ".venv\Scripts\python.exe" tensorflow tensorflow-intel keras tensorboard tensorboard-data-server >nul 2>&1

rem the download cache is several GB and not needed once everything is installed
"%UV%" cache clean >nul 2>&1
rmdir /s /q "%~dp0uv-cache" >nul 2>&1
echo.
echo  Done.

:success
copy /y requirements.txt libs.ok >nul
echo ok> "%~dp0setup-done.flag"
exit /b 0

:nouv
echo.
echo  Could not download uv. Check your internet connection.

:failed
echo failed> "%~dp0setup-failed.flag"
echo.
echo  Setup did not finish. Check your internet connection and open Tabber again to retry.
echo  Nothing already downloaded is fetched again. Details are in setup.log in this folder.
echo  This window closes in 30 seconds.
timeout /t 30 >nul
exit /b 1
