@echo off
cd /d "%~dp0"
where uv >nul 2>&1 || (echo Install uv first: https://docs.astral.sh/uv/ & pause & exit /b 1)
if not exist .venv\Scripts\python.exe uv venv -p 3.11 .venv || (pause & exit /b 1)
uv pip install -q -p .venv\Scripts\python.exe -r requirements.txt || (pause & exit /b 1)
start "" .venv\Scripts\pythonw.exe run.py
