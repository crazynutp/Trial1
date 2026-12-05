@echo off
setlocal
cd /d "%~dp0\.."
if not exist "logs" mkdir "logs"
echo =================================================================== >> logs\tracker.log
echo [%date% %time%] Starting Market-Close Follow-Through Tracker... >> logs\tracker.log
echo =================================================================== >> logs\tracker.log
python scripts\track_follow_through.py >> logs\tracker.log 2>&1
echo [%date% %time%] Tracker execution finished. Exit code: %errorlevel% >> logs\tracker.log
echo. >> logs\tracker.log
endlocal
