@echo off
rem ===========================================================
rem  Unstick the SR430: send PAUS + AUX1 0, then verify ready.
rem  ASCII only / CRLF / cd with trailing dot.
rem  PREREQ: LabVIEW and the resident daemon must be closed.
rem ===========================================================
cd /d "%~dp0."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONIOENCODING="

echo.
echo ===========================================================
echo  SR430 unstick : PAUS + AUX1 0
echo  Make sure LabVIEW and the daemon are already closed.
echo ===========================================================
echo.
"%~dp0py32\python.exe" -u "%~dp0py32\sr430_unstick.py"
echo.
echo  Press any key to close this window.
pause >nul
