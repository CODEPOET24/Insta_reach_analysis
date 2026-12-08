@echo off
setlocal
cd /d "%~dp0.."
call venv\Scripts\activate.bat
python manage.py cleanup_instagram_cache
