@echo off
REM Pull, transcribe and SOP-check voice-logger clips for the date(s) you choose.
REM   Enter one date (05-11-2026), two dates for a range (01-11-2026 05-11-2026), or just press Enter for yesterday.
REM   For Task Scheduler: run_daily.bat yesterday
cd /d "%~dp0"
set "DATES=%*"
if "%DATES%"=="" set /p DATES=Date(s) to process [DD-MM-YYYY, or two dates for a range, Enter = yesterday]: 
.venv\Scripts\python daily.py %DATES%
pause
