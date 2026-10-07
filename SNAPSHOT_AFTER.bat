@echo off
rem ===========================================================
rem  %s
rem  ASCII only / CRLF / cd with trailing dot. Do not retype.
rem ===========================================================
echo.
echo ===========================================================
cd /d "%~dp0."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONIOENCODING="

echo  SR430 snapshot : AFTER
echo  This one is compared against before.json automatically.
echo ===========================================================
echo.
"%~dp0py32\python.exe" -u "%~dp0py32\sr430_snapshot_diff.py" after --vs before
echo.
echo  Saved as after.json in the SR430 snapshot folder.
echo.
echo  Press any key to close this window.
pause >nul
