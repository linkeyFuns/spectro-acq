@echo off
rem ===========================================================
rem  SCAN SPEED TEST - small 21-point scan on the REAL rig,
rem  to verify the 2026-09-26 speed-up end to end.
rem
rem  BEFORE YOU START - make sure:
rem    1. Daemon is running (double-click RUN_SPECTRO_GUI.bat)
rem    2. PMT high voltage at working point (-1000 V)
rem    3. Exit flipper mirror = position 1
rem    4. Light source stable, room lights OFF
rem
rem  WHAT TO LOOK FOR in the daemon window:
rem    - "BINB? first check passed"  -> binary read verified vs ASCII
rem    - elapsed seconds per point    -> expect about 2.4 s (was 6.7 s)
rem
rem  21 points x ~2.4 s = about 1 minute.  (was about 2.3 minutes)
rem
rem  IMPORTANT: if sp_worker.py was just edited, you MUST restart the
rem  resident service first (STOP_SPECTRO_DAEMON.bat then
rem  START_SPECTRO_DAEMON.bat), otherwise the old code keeps running.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul

set "SCAN_ARGS=start=500,stop=600,step=5,nrec=1,bwth=14,grating=0,bg_sub=1,save_bins=0,tag=speedtest"

echo ===========================================================
echo  SCAN SPEED TEST  (21 points, about 1 minute)
echo -----------------------------------------------------------
echo  Args: %SCAN_ARGS%
echo ===========================================================
echo.
pause

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 600 "scan:%SCAN_ARGS%"

echo.
echo -----------------------------------------------------------
echo  Plotting the spectrum ...
echo -----------------------------------------------------------
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\do_plot.py"

echo.
echo [done] press any key to close this window
pause >nul
