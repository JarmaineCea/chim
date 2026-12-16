@echo off
setlocal
cd /d "%~dp0"
if exist "%USERPROFILE%\chim\.venv\Scripts\python.exe" (
    "%USERPROFILE%\chim\.venv\Scripts\python.exe" -B dashboard\server.py
) else (
    python -B dashboard\server.py
)
if errorlevel 1 pause
