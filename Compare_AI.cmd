@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
call Setup.cmd
if errorlevel 1 exit /b 1
:run
echo Synthetic benchmark. The model run uses your configured account and can incur charges.
".venv\Scripts\python.exe" compare_ai.py --live
set "result=%errorlevel%"
if "%result%"=="2" echo Live comparison incomplete. Check your model access, key and network.
exit /b %result%
