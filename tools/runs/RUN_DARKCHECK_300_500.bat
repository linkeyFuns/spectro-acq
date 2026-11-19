@echo off
rem ===========================================================
rem  DARK CHECK 300-500 nm - force BWTH=14, no auto select
rem
rem  Use this ONLY to verify light leak:
rem    1. Cap the MONOCHROMATOR ENTRANCE slit (metal cap / black tape),
rem       not just the fibre.
rem    2. Turn OFF or fully cover the Hg lamp.
rem    3. Room lights OFF.
rem    4. Keep standard optics: slit 10 um, exit 25, grating 1,
rem       filter 1, flipper2 = 1.
rem    5. HV stays at the operating point (-1000 V, Local manual);
rem       the program can only record hv_manual, not the real panel value.
rem
rem  This scan forces BWTH=14 (0.3355 s window). It does NOT use auto
rem  BWTH selection, so a light leak cannot silently switch to BWTH=8
rem  and inflate cps by ~64x.
rem
rem  Range 300-500 nm, step 10 nm, 21 points, about 1 minute.
rem  Note: 300-400 nm has no dark baseline; this is a diagnostic scan.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >/dev/null

set "START=300"
set "STOP=500"
set "STEP=10"
set "BWTH=14"
set "HV=-1000"
set "NOTE=darkcheck"

echo ===========================================================
echo  DARK CHECK %START%-%STOP% nm, step %STEP%, FORCED BWTH=%BWTH%
echo  HV registered %HV% V (Local manual)
echo  *** CHECK THE PANEL: HV must be ON at -1000 V. ***
echo  *** The program CANNOT read the real panel value. ***
echo  CAP THE MONOCHROMATOR ENTRANCE, LAMP OFF/COVERED, ROOM LIGHTS OFF.
echo ===========================================================
echo.
pause

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 20 status
if errorlevel 2 (
  echo [STOP] Cannot reach the daemon. Start START_SPECTRO_DAEMON.bat first.
  pause
  exit /b 2
)

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 600 "scan:start=%START%,stop=%STOP%,step=%STEP%,nrec=1,bwth=%BWTH%,grating=0,gr_switch=0,hv_manual=%HV%,bg_sub=none,save_bins=0,note=%NOTE%"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" echo [done] dark check finished. Send the CSV path for analysis.
if not "%RC%"=="0" echo [FAIL] dark check returned %RC%.
echo.
pause
exit /b %RC%
