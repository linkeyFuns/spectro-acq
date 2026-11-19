@echo off
rem ===========================================================
rem  PLASMA SURVEY - find real plasma lines (no Hg-lamp data)
rem
rem  Range 400-460 nm, step 0.1 nm, nrec 8, BWTH 14,
rem  bg_sub=scan (new 400-700 dark baseline), DCLV -0.002.
rem  Runtime about 45 minutes. 601 points.
rem
rem  BEFORE YOU START:
rem    1. Plasma source ON and stable; room lights OFF
rem    2. Fibre / collection mirror clamped; do not touch during run
rem    3. HV at working point, Local mode: confirm the PANEL reading
rem       (software only records the hv_manual value you type here)
rem    4. Standard optics: slit 10 um, exit 25, grating 1, filter 1,
rem       flipper2 = 1, BWTH 14
rem    5. Daemon/GUI running (START_SPECTRO_DAEMON.bat)
rem
rem  This script does NOT change HV, grating, slit or filter.
rem  It only scans wavelength and triggers.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >/dev/null

set "START=400"
set "STOP=460"
set "STEP=0.1"
set "NREC=8"
set "BWTH=14"
set "HV=-1000"
set "NOTE=plasma-survey"
set "LOG=plasma_survey.log"

echo ===========================================================
echo  Plasma survey: %START%-%STOP% nm, step %STEP%, nrec %NREC%
echo  BWTH=%BWTH%, bg_sub=scan, HV registered %HV% V (Local manual)
echo  About 45 minutes. Keep the fibre / optics untouched.
echo ===========================================================
echo.
pause

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 20 status >>"%LOG%" 2>&1
if errorlevel 2 (
  echo [STOP] Cannot reach the daemon. Start START_SPECTRO_DAEMON.bat first.
  pause
  exit /b 2
)

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 7200 "scan:start=%START%,stop=%STOP%,step=%STEP%,nrec=%NREC%,bwth=%BWTH%,grating=0,gr_switch=0,hv_manual=%HV%,bg_sub=scan,save_bins=0,note=%NOTE%" >>"%LOG%" 2>&1
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" echo [done] survey finished. Log: %LOG%
if not "%RC%"=="0" echo [FAIL] survey returned %RC%. See %LOG%
echo.
pause
exit /b %RC%
