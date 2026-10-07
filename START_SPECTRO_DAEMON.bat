@echo off
rem ===========================================================
rem  Spectrograph resident-service launcher  (ASCII only)
rem  Keeps the monochromator + SR430 connected around the clock,
rem  so the GUI opens "already connected".
rem  KEEP THIS WINDOW OPEN (minimize is fine). Closing it stops
rem  the service and releases the instruments.
rem ===========================================================
chcp 437 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

if not exist "%~dp0py32\python.exe" (
  echo.
  echo Cannot find py32\python.exe - service not started.
  pause
  exit /b 1
)

echo ===========================================================
echo  Starting resident service (first connect takes ~20 s)
echo ===========================================================
echo.
"%~dp0py32\python.exe" -u "%~dp0py32\spectro_daemon.py"
set "RC=%ERRORLEVEL%"
echo.
echo ===========================================================
echo  Service exited (code %RC%)
echo   - "already running" above means it is fine: just open the GUI
echo   - otherwise send a screenshot of this window
echo     log: daemon_YYYYMMDD.log inside the snapshot folder
echo ===========================================================
pause
exit /b %RC%
