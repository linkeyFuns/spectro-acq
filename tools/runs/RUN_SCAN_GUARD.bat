@echo off
rem ===========================================================
rem  Wavelength-scan watchdog + safe shutdown (scan_guard)
rem
rem  Waits for the running wavelength scan to finish NORMALLY at
rem  1000 nm, verifies the exported CSV is complete, THEN closes
rem  the light path in order: entrance slit -> exit flipper home
rem  (port 0, PMT no longer illuminated).  Nothing hardware is
rem  touched unless the data checks out.
rem
rem  Full log : logs\scan_guard_YYYYMMDD_HHMMSS.log
rem  Report   : report_YYYYMMDD_HHMMSS.md
rem
rem  Options  : add "--dry-run" to monitor+verify only (no hardware)
rem              "--keep-daemon" closes the slit but leaves the
rem              daemon/flipper alone.
rem  Exit code: 0 ok / 10 data check failed / 11 partial shutdown
rem              12 watchdog failed / 13 daemon unreachable
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul

echo ===========================================================
echo  Scan watchdog: waiting for scan_done (1000 nm) ...
echo  Press Ctrl+C to abort - no hardware action will be taken.
echo ===========================================================
echo.

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\scan_guard.py" %*
set "RC=%ERRORLEVEL%"

echo.
echo -----------------------------------------------------------
if "%RC%"=="0" (
  echo  [OK] data verified - slit closed, flipper homed ^(PMT safe^)
) else if "%RC%"=="10" (
  echo  [DATA] export check failed - NO hardware action taken
) else if "%RC%"=="11" (
  echo  [PARTIAL] shutdown incomplete - check the report
) else if "%RC%"=="12" (
  echo  [WATCH] scan did not end normally - NO hardware action
) else (
  echo  [CONN] daemon unreachable - NO hardware action ^(rc=%RC%^)
)
echo -----------------------------------------------------------
echo.
pause
