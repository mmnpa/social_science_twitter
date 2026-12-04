@echo off
REM Runs the curator once. Task Scheduler calls this every 4 hours.
cd /d "%~dp0\..\.."
call .venv\Scripts\activate.bat
python -m curator run >> data\scheduler.log 2>&1
