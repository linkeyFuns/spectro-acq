@echo off
rem ===========================================================
rem  250-800 baseline scan  (0.1 nm, auto grating switch at 575)
rem
rem  Runtime about 2.5-3.5 hours.  Do not touch the fibre/lamp.
rem
rem  BEFORE YOU START:
rem    - lamp warm 15 min, room lights OFF
rem    - entrance slit 10 um, exit slit scale 25
rem    - PMT HV -1005 V (panel, Local mode)
rem    - fibre clamped and fully seated; clean the SMA if it was loose
rem    - the GUI daemon is running
rem
rem  Output: SNAP_DIR\spectrum_*.csv
rem          baseline_lines_summary.txt  (line-by-line check)
rem  Log   : baseline_250_800.log
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul
set "PY=%~dp0..\..\py32\python.exe"
set "CL=%~dp0..\..\py32\sp_client.py"
set "LOG=%~dp0..\..\baseline_250_800.log"
set "HV=-1005"

echo ===== baseline start %TIME% =====>>"%LOG%"
"%PY%" -u "%CL%" status --timeout 20 >>"%LOG%" 2>&1
if errorlevel 2 (
  echo.
  echo [STOP] Cannot reach the spectro daemon.
  echo        Start RUN_SPECTRO_GUI.bat or START_SPECTRO_DAEMON.bat first.
  pause
  exit /b 2
)

echo scan 250-800 nm at 0.1 nm, auto grating switch at 575 nm
echo        this takes about 2.5-3.5 hours
"%PY%" -u "%CL%" scan:start=250,stop=800,step=0.1,nrec=1,grating=0,gr_switch=575,bg_sub=0,save_bins=0,hv_manual=%HV% --timeout 18000 >>"%LOG%" 2>&1

echo building the line check
"%PY%" -u "%~dp0..\..\tools\baseline_lines.py" >>"%LOG%" 2>&1

echo ===== baseline done %TIME% =====>>"%LOG%"
echo.
echo ===========================================================
echo  Baseline line check:
echo ===========================================================
type "%~dp0..\..\baseline_lines_summary.txt"
echo.
echo  Full log: %LOG%
pause >nul
