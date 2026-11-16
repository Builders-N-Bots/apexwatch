@echo off
cd /d "%~dp0..\.."
".venv\Scripts\apexwatch.exe" run -c config.yaml
pause
