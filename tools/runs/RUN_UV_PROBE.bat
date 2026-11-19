@echo off
rem ===========================================================
rem  UV probe  (2026-10-21)
rem
rem  Measures 253.65 / 365.02 / 435.84 / 546.07 at the
rem  current filter position and prints UV/visible ratios.
rem
rem  Use it for:
rem    - fibre held directly in front of the lamp (collector bypass)
rem    - lamp aimed straight into the monochromator port (fibre bypass)
rem
rem  BEFORE YOU START:
rem    - lamp warm 15 min, room lights OFF
rem    - grating 1, entrance slit 10 um, exit slit scale 25
rem    - PMT HV -1005 V (panel, Local mode)
rem    - fibre clamped; nobody touches it during a run
rem
rem  Log: uv_probe.log   Summary: uv_probe_summary.txt
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul
set "PY=%~dp0..\..\py32\python.exe"
set "CL=%~dp0..\..\py32\sp_client.py"
set "LOG=%~dp0..\..\uv_probe.log"
set "HV=-1005"

echo ===== probe start %TIME% =====>>"%LOG%"
"%PY%" -u "%CL%" status --timeout 20 >>"%LOG%" 2>&1
if errorlevel 2 (
  echo.
  echo [STOP] Cannot reach the spectro daemon.
  pause
  exit /b 2
)

"%PY%" -u "%CL%" optics:grating=1 --timeout 180 >>"%LOG%" 2>&1
ping -n 71 127.0.0.1 >nul
"%PY%" -u "%CL%" check --timeout 90 >>"%LOG%" 2>&1

"%PY%" -u "%~dp0..\..\tools\wlcal_autoupdate.py" off >>"%LOG%" 2>&1
if errorlevel 1 (
  echo [STOP] Cannot freeze the wlcal auto-update.  See uv_probe.log
  pause
  exit /b 3
)

echo 253.65 nm
"%PY%" -u "%CL%" wlcal:253.65,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1
echo 365.02 nm
"%PY%" -u "%CL%" wlcal:365.02,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1
echo 435.84 nm
"%PY%" -u "%CL%" wlcal:435.84,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1
echo 546.07 nm
"%PY%" -u "%CL%" wlcal:546.07,1.0,0.1,hv_manual=%HV% --timeout 600 >>"%LOG%" 2>&1

del /q "%~dp0..\..\uv_probe_summary.txt" 2>nul
"%PY%" -u "%~dp0..\..\tools\uv_probe_report.py" --minutes 15 >>"%LOG%" 2>&1
"%PY%" -u "%~dp0..\..\tools\wlcal_autoupdate.py" on >>"%LOG%" 2>&1
if errorlevel 1 echo [WARN] auto_update restore failed - see log

echo ===== probe done %TIME% =====>>"%LOG%"
echo.
echo ===========================================================
echo  UV probe result:
echo ===========================================================
type "%~dp0..\..\uv_probe_summary.txt"
echo.
echo  Full log: %LOG%
pause >nul
