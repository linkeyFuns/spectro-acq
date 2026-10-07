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

echo  Watching files written by the original LabVIEW program
echo  Passive: reads the file system only, does not touch GPIB.
echo  Duration 1800 s. Press Ctrl+C to stop early.
echo ===========================================================
echo.
"%~dp0py32\python.exe" -u "%~dp0tools\watch_newfiles.py" --sec 1800
echo.
echo  Press any key to close this window.
pause >nul
