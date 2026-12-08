@echo off
title Instagram Analytics - Django HTTPS Server
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    echo ERROR: venv was not found.
    echo Run setup_venv.bat first.
    pause
    exit /b 1
)

call "venv\Scripts\activate.bat"
python manage.py runserver_https

pause
