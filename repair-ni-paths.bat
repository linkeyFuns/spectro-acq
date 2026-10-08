@echo off
setlocal
REM ============================================================
REM  Repair NI paths after the NI-folder relocation.
REM  NO administrator rights required.
REM
REM  1) re-create the directory junction  C:\National Instruments
REM     -> C:\Program Files (x86)\National Instruments
REM  2) make sure every file referenced by the 32-bit COM
REM     registrations (which point to the old Desktop folder)
REM     exists again
REM ============================================================

set "PY=C:\Users\15418\.workbuddy\binaries\python\versions\3.13.12\python.exe"
set "DIR=C:\Users\15418\WorkBuddy\2026-09-09-10-02-24"

echo ============================================================
echo   Repairing NI paths
echo ============================================================
echo.

if not exist "%PY%" (
    echo [ERROR] python not found: %PY%
    echo.
    pause
    exit /b 1
)

echo [1/2] junction  C:\National Instruments
"%PY%" "%DIR%\tools\onetime\make_ni_junction.py"
echo.

echo [2/2] desktop COM files
"%PY%" "%DIR%\tools\onetime\restore_desktop_com.py"
echo.

echo ============================================================
echo   Done. If both steps report SUCCESS / OK, NI software
echo   (LabVIEW, Measurement ^& Automation Explorer) should work.
echo ============================================================
echo.
pause
exit /b 0
