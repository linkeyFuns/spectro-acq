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

echo  SR430 snapshot : BEFORE
echo  Make sure the original LabVIEW program is stopped.
echo ===========================================================
echo.
"%~dp0py32\python.exe" -u "%~dp0py32\sr430_snapshot_diff.py" before
echo.
echo  Saved as before.json in the SR430 snapshot folder.
echo.
echo  Press any key to close this window.
pause >nul
