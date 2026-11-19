@echo off
rem ===========================================================
rem  PLASMA WEAK LINE - SNR on a selected line
rem
rem  Default 404.16-405.16 nm (centre 404.66), step 0.1 nm,
rem  nrec 100, BWTH 14, bg_sub=scan, DCLV -0.002.
rem  Runtime about 7 minutes. 11 points.
rem
rem  AFTER the survey: edit START/STOP below to the selected line
rem  (centre +/- 0.5 nm). Keep the same optics and HV.
rem
rem  BEFORE YOU START:
rem    - plasma source ON and stable; fibre/optics untouched
rem    - Local HV: confirm the PANEL reading; software only records
rem      the hv_manual value below
rem    - dark baseline from 2026-10-27 (400-700 nm) is in place
rem
rem  This script does NOT change HV, grating, slit or filter.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >/dev/null

set "START=404.16"
set "STOP=405.16"
set "STEP=0.1"
set "NREC=100"
set "BWTH=14"
set "HV=-1000"
set "NOTE=plasma-line"

echo ===========================================================
echo  Plasma weak line: %START%-%STOP% nm, step %STEP%, nrec %NREC%
echo  BWTH=%BWTH%, bg_sub=scan, HV registered %HV% V (Local manual)
echo  About 7 minutes. Edit START/STOP after the survey if needed.
echo ===========================================================
echo.
pause

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 20 status
if errorlevel 2 (
  echo [STOP] Cannot reach the daemon. Start START_SPECTRO_DAEMON.bat first.
  pause
  exit /b 2
)

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 1800 "scan:start=%START%,stop=%STOP%,step=%STEP%,nrec=%NREC%,bwth=%BWTH%,grating=0,gr_switch=0,hv_manual=%HV%,bg_sub=scan,save_bins=0,note=%NOTE%"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" echo [done] weak-line scan finished.
if not "%RC%"=="0" echo [FAIL] weak-line scan returned %RC%.
echo.
pause
exit /b %RC%
