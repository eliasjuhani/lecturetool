@echo off
title Luennot
cd /d "%~dp0"
rem open the page once the server has had a moment to start
start "" /b cmd /c "timeout /t 6 /nobreak >nul & start http://localhost:8000"
".venv\Scripts\python.exe" app.py
pause
