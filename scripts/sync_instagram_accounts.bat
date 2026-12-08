@echo off
setlocal
cd /d "%~dp0.."
call venv\Scripts\activate.bat
python manage.py sync_instagram_accounts
