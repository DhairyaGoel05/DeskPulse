@echo off
setlocal
echo DeskPulse Hybrid v4.3.1
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto deps
py -3.12 -c "import sys; assert sys.maxsize > 2**32" >nul 2>&1
if not errorlevel 1 (
  py -3.12 -m venv .venv
  goto check
)
python -c "import sys; assert sys.version_info[:2] == (3,12) and sys.maxsize > 2**32" >nul 2>&1
if errorlevel 1 goto missing
python -m venv .venv
:check
if not exist ".venv\Scripts\python.exe" goto missing
:deps
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto fail
echo DeskPulse is ready. Use Start_DeskPulse.cmd
exit /b 0
:missing
echo Please install 64-bit Python 3.12 from your approved catalog or python.org.
:fail
echo Setup did not finish. Check the error above and see README.md.
pause
exit /b 1
