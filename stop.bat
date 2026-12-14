@echo off
curl.exe -s -X POST -H "X-Tabber: 1" http://127.0.0.1:8000/quit >nul && (echo Tabber stopped.) || (echo Tabber was not running.)
timeout /t 3 >nul
