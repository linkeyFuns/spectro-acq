@echo off
REM Self test: synthetic spectrum, no lab data, no network.
setlocal
cd /d "%~dp0.."
if exist "env\Scripts\python.exe" (
  "env\Scripts\python.exe" selftest.py
) else (
  python selftest.py
)
echo.
pause
