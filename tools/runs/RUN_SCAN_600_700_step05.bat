@echo off
rem ===========================================================
rem  Wavelength scan - 600 to 700 nm, 0.5 nm step   [speed-up build]
rem
rem  Speed-up build 2026-09-26 (stability verified 2026-09-27):
rem  binary BINB? read (0.06 s) + BWTH=14 window + SCAN? polling.
rem  Per point ~2.5 s (was 6.66 s).
rem
rem  Default: 600 -> 700 nm, 0.5 nm step => 201 points, about 7.9 minutes.
rem
rem  CUSTOMIZE: edit the numbers below, then double-click.
rem    SCAN_START / SCAN_STOP  = range in nm (change to scan other bands)
rem    SCAN_STEP              = step in nm (5 = survey / 2 / 1 / 0.5 = fine)
rem    SCAN_NREC              = records per point (more = less noise, slower)
rem    SCAN_BWTH              = window preset 0..19 (14 ~ 50000 cps; -1 = auto)
rem    SCAN_TAG               = suffix of the output CSV filename
rem
rem  Resume an interrupted scan by adding
rem    ,resume_from=<full path of that spectrum_*.csv>
rem
rem  NOTE: start the daemon first (RUN_SPECTRO_GUI.bat).
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul

set "SCAN_START=600"
set "SCAN_STOP=700"
set "SCAN_STEP=0.5"
set "SCAN_NREC=1"
set "SCAN_BWTH=14"
set "SCAN_TAG=600to700_s05"
set "SCAN_ARGS=start=%SCAN_START%,stop=%SCAN_STOP%,step=%SCAN_STEP%,nrec=%SCAN_NREC%,bwth=%SCAN_BWTH%,grating=0,bg_sub=1,save_bins=0,tag=%SCAN_TAG%"

echo ===========================================================
echo  Wavelength scan 600-700 nm / 0.5 nm   (speed-up build)
echo -----------------------------------------------------------
echo  Args: %SCAN_ARGS%
echo  About 201 points, roughly 7.9 minutes.
echo.
echo  BEFORE YOU START - make sure:
echo    1. Daemon is running (RUN_SPECTRO_GUI.bat)
echo    2. PMT high voltage at working point (-1000 V)
echo    3. Exit flipper mirror = position 1
echo    4. Light source stable, room lights OFF
echo    5. Do NOT close this window while scanning (Ctrl+C to stop)
echo ===========================================================
echo.
pause

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 3600 "scan:%SCAN_ARGS%"

echo.
echo -----------------------------------------------------------
echo  Plotting the spectrum ...
echo -----------------------------------------------------------
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\do_plot.py"

echo.
echo [done] press any key to close this window
pause >nul
