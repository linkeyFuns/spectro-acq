@echo off
rem ===========================================================
rem  Filter-wheel UV sweep   (2026-10-21)
rem
rem  For each of the 6 wheel positions, measure 4 Hg lines:
rem      253.65 / 365.02 / 435.84 / 546.07 nm
rem  Goal: find out whether one position passes UV.
rem
rem  Runtime about 30-40 minutes. It drives the filter motor
rem  and the grating turret (noises are normal).
rem
rem  BEFORE YOU START:
rem    - Hg lamp on and warm for 15 minutes
rem    - room lights OFF (fluorescent tubes have a 253.7 nm line)
rem    - fibre and lamp CLAMPED, do not touch them during the run
rem    - PMT high voltage at -1005 V (panel, Local mode)
rem    - grating 1 / entrance slit 10 um / exit slit scale 25
rem    - the GUI daemon is running (this script talks to it)
rem
rem  Data: SNAP_DIR\wlcal_*.csv  (SNAP_DIR = the snapshot folder)
rem  Log : filter_sweep.log
rem
rem  NOTE: wlcal auto-writes its offset into the calibration file even
rem  when the peak is pure noise.  This sweep therefore switches
rem  auto_update OFF first and back ON at the end.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul
set "PY=%~dp0..\..\py32\python.exe"
set "CL=%~dp0..\..\py32\sp_client.py"
set "LOG=%~dp0..\..\filter_sweep.log"
set "HV=-1005"

echo ===== sweep start %TIME% =====>>"%LOG%"

"%PY%" -u "%CL%" status --timeout 20 >>"%LOG%" 2>&1
if errorlevel 2 (
  echo.
  echo [STOP] Cannot reach the spectro daemon.
  echo        Start RUN_SPECTRO_GUI.bat or START_SPECTRO_DAEMON.bat first,
  echo        then run this script again.
  echo.
  pause
  exit /b 2
)

echo [pre] freeze wlcal auto-update (keep the calibration table untouched)
"%PY%" -u "%~dp0..\..\tools\wlcal_autoupdate.py" off >>"%LOG%" 2>&1
if errorlevel 1 (
  echo.
  echo [STOP] Cannot freeze the wlcal auto-update.  See filter_sweep.log
  pause
  exit /b 3
)

echo [1/4] grating to 1  (turret moves, about 60 s)
"%PY%" -u "%CL%" optics:grating=1 --timeout 180 >>"%LOG%" 2>&1
ping -n 71 127.0.0.1 >nul
"%PY%" -u "%CL%" check --timeout 90 >>"%LOG%" 2>&1

echo [2/4] six filter positions, four lines each
for %%N in (1 2 3 4 5 6) do (
  echo.
  echo   ---- filter position %%N ----
  echo ===== filter %%N =====>>"%LOG%"
  "%PY%" -u "%CL%" optics:filter=%%N --timeout 90 >>"%LOG%" 2>&1
  ping -n 9 127.0.0.1 >nul
  "%PY%" -u "%CL%" check --timeout 90 >>"%LOG%" 2>&1
  echo       253.65 nm
  "%PY%" -u "%CL%" wlcal:253.65,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1
  echo       365.02 nm
  "%PY%" -u "%CL%" wlcal:365.02,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1
  echo       435.84 nm
  "%PY%" -u "%CL%" wlcal:435.84,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1
  echo       546.07 nm
  "%PY%" -u "%CL%" wlcal:546.07,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1
)

echo [3/4] restore filter 1 and repeat 546.07 (drift check)
"%PY%" -u "%CL%" optics:filter=1 --timeout 90 >>"%LOG%" 2>&1
ping -n 9 127.0.0.1 >nul
"%PY%" -u "%CL%" check --timeout 90 >>"%LOG%" 2>&1
"%PY%" -u "%CL%" wlcal:546.07,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1

echo [4/4] restore BWTH=14 and build the summary table
"%PY%" -u "%CL%" sr430:set:BWTH=14 --timeout 90 >>"%LOG%" 2>&1
del /q "%~dp0..\..\filter_sweep_summary.txt" "%~dp0..\..\filter_sweep_summary.csv" 2>nul
"%PY%" -u "%~dp0..\..\tools\filter_sweep_report.py" --hours 2 >>"%LOG%" 2>&1
"%PY%" -u "%~dp0..\..\tools\wlcal_autoupdate.py" on >>"%LOG%" 2>&1
if errorlevel 1 echo [WARN] auto_update restore failed - see log


echo ===== sweep done %TIME% =====>>"%LOG%"
echo.
echo ===========================================================
echo  Done. Summary:
echo ===========================================================
type "%~dp0..\..\filter_sweep_summary.txt"
echo.
echo  Full log : %LOG%
echo  Raw data : SNAP_DIR\wlcal_*.csv
echo  Press any key to close.
pause >nul
