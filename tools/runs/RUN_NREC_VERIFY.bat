@echo off
rem ===========================================================
rem  nrec accumulation verification (release rc69)
rem
rem  Runs two short scans at the same 3 wavelengths:
rem      nrec=1  -> file note nrec1
rem      nrec=8  -> file note nrec8
rem  Then tools\nrec_verify.py compares total_counts and row nrec.
rem
rem  PASS: nrec=8 rows show 8; N8/N1 ~= 8 after source-drift
rem        normalization; tail line nrec_got=8.
rem  FAIL: row nrec=1 / N ratio ~1 -> RSCN not accepted or old code.
rem
rem  BEFORE YOU START:
rem    1. GUI/daemon running (START_GUI.bat or RUN_SPECTRO_GUI.bat)
rem    2. Light source ON and stable; room lights OFF
rem    3. PMT HV at working point (-1000 V, check panel)
rem    4. Exit flipper mirror position 1; slit/filter unchanged
rem    5. Do NOT change optics during the two scans
rem
rem  This script does NOT change HV, grating, slit or filter.
rem  It only moves wavelength 600.2..600.4 nm and triggers.
rem  To test another line, edit WL_START/WL_STOP/WL_STEP below.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >/dev/null

set "WL_START=600.2"
set "WL_STOP=600.4"
set "WL_STEP=0.1"
set "BWTH=14"
set "HV=-1000"
set "COMMON=start=%WL_START%,stop=%WL_STOP%,step=%WL_STEP%,bwth=%BWTH%,grating=0,gr_switch=0,hv_manual=%HV%,bg_sub=none,save_bins=0"

echo ===========================================================
echo  nrec verification: %WL_START% - %WL_STOP% nm, step %WL_STEP%
echo  nrec=1 then nrec=8, BWTH=%BWTH%, HV=%HV% V
echo  The two scans take about 10-30 s.
echo ===========================================================
echo.
pause

echo.
echo [1/2] nrec=1 ...
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 180 "scan:%COMMON%,nrec=1,note=nrec1"
if errorlevel 1 goto fail

echo.
echo [2/2] nrec=8 ...
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 300 "scan:%COMMON%,nrec=8,note=nrec8"
if errorlevel 1 goto fail

echo.
echo -----------------------------------------------------------
echo  Comparing the two files ...
echo -----------------------------------------------------------
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\nrec_verify.py" --minutes 20
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" echo [RESULT] PASS - nrec really accumulates.
if not "%RC%"=="0" echo [RESULT] FAIL - see the table above.
echo.
pause
exit /b %RC%

:fail
echo.
echo [FAIL] sp_client returned an error. Check daemon / instrument status.
pause
exit /b 1
