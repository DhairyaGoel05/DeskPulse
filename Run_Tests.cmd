@echo off
setlocal
echo DeskPulse Hybrid v4.3.1
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
call Setup.cmd
if errorlevel 1 exit /b 1
:run
".venv\Scripts\python.exe" -m pytest -q
if errorlevel 1 goto fail
".venv\Scripts\python.exe" evaluate.py
if errorlevel 1 goto fail
".venv\Scripts\python.exe" fleet_replay.py --devices 60000
if errorlevel 1 goto fail
echo Done.
pause
exit /b 0
:fail
echo Check the error above. If installation was interrupted, run Setup.cmd again.
pause
exit /b 1
