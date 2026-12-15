@echo off
cd /d "%~dp0"
rem Stop a Tabber that is already running (and any separation it started), so this launch gets the latest code.
powershell -NoProfile -Command "foreach($c in Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue){ $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $c.OwningProcess); if($p.CommandLine -match 'run\.py'){ taskkill /T /F /PID $p.ProcessId | Out-Null; Start-Sleep 1 } else { Write-Host 'Port 8000 is being used by another program.'; exit 1 } }; exit 0" || (pause & exit /b 1)
where uv >nul 2>&1 || (echo Install uv first: https://docs.astral.sh/uv/ & pause & exit /b 1)
if not exist .venv\Scripts\python.exe uv venv -p 3.11 .venv || (pause & exit /b 1)
uv pip install -q -p .venv\Scripts\python.exe -r requirements.txt --override overrides.txt || (pause & exit /b 1)
if "%~1"=="console" (.venv\Scripts\python.exe run.py --console & pause) else start "" .venv\Scripts\pythonw.exe run.py
