@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
call Setup.cmd
if errorlevel 1 exit /b 1
:run
".venv\Scripts\python.exe" run.py --employee-only --tray --no-open
if errorlevel 1 goto fail
echo Done.
pause
exit /b 0
:fail
echo Check the error above. If installation was interrupted, run Setup.cmd again.
pause
exit /b 1
