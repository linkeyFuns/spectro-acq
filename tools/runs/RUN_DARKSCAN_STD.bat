@echo off
rem ===========================================================
rem  Dark-count baseline scan (darkscan) - standard conditions
rem
rem  IMPORTANT: COVER the fibre / lamp completely before starting.
rem  This measures PMT + stray-light dark counts at each wavelength.
rem  If the lamp is on, the "baseline" will be lamp light, not dark.
rem
rem  Standard conditions:
rem    entrance slit 10 um, exit slit scale 25, grating 1,
rem    filter 1, flipper2 = 1, BWTH 14, HV -1000 V manual.
rem  HV is MANUAL (Local mode): the program only records the value
rem  you type here; it cannot read the real panel voltage.
rem
rem  Range 300-700 nm, step 10 nm, nrec=1, about 2-3 minutes.
rem  Output: fixed-name dark baseline CSV (overwritten next time)
rem          plus a timestamped archive copy in the snapshot folder.
rem
rem  If your next scans need another range/grating, edit START/STOP
rem  and make sure the current grating matches the measured segment.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >/dev/null

set "START=300"
set "STOP=700"
set "STEP=10"
set "BWTH=14"
set "HV=-1000"
set "TAG=std-hg-20261027"

echo ===========================================================
echo  Dark baseline: %START%-%STOP% nm, step %STEP%, BWTH=%BWTH%
echo  HV registered: %HV% V (manual Local; real value = panel)
echo  COVER THE FIBRE / LAMP NOW.
echo ===========================================================
echo.
pause

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 900 "darkscan:start=%START%,stop=%STOP%,step=%STEP%,nrec=1,bwth=%BWTH%,hv_manual=%HV%,tag=%TAG%"
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" echo [done] dark baseline written. Check the fixed-name baseline CSV header.
if not "%RC%"=="0" echo [FAIL] darkscan returned %RC%. Check the log above.
echo.
pause
exit /b %RC%
