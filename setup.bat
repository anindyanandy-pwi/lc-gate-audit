@echo off
REM One-time installer for any Windows PC. Needs Python 3.10+ (https://www.python.org/downloads/ - tick "Add python.exe to PATH").
cd /d "%~dp0"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
%PY% --version || (echo Python not found. Install it from python.org and run setup.bat again. & pause & exit /b 1)
if not exist .venv %PY% -m venv .venv
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python check_setup.py
pause
