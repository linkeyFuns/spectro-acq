@echo off
rem ============================================================
rem  Shamrock SR-500i USB "soft replug"  (run as Administrator)
rem  Restarts the USB device node so the Andor SDK can talk again,
rem  without physically unplugging the cable.
rem  Safe & reversible. All commands use absolute paths.
rem ============================================================
setlocal
chcp 65001 >nul
set "ROOT=%~dp0"
set "DEV=USB\VID_0403&PID_D493\SR-2357"

echo ============================================================
echo  Step 0  Admin check
echo ============================================================
%SystemRoot%\System32\fltmc.exe >nul 2>&1
if errorlevel 1 (
  echo  [X] Not elevated. Right-click this file -^> "Run as administrator".
  echo.
  pause
  exit /b 1
)
echo  [OK] Running elevated.

echo.
echo ============================================================
echo  Step 1  Restart USB device node (soft replug)
echo ============================================================
%SystemRoot%\System32\pnputil.exe /restart-device "%DEV%"
echo.
echo  Wait 5 s for the device to re-enumerate...
%SystemRoot%\System32\timeout.exe /t 5 /nobreak >nul

echo.
echo ============================================================
echo  Step 2  Verify with SDK probe (may take 10-60 s)
echo ============================================================
"%ROOT%py32\python.exe" -u "%ROOT%py32\sham_probe.py"
echo.
echo  ok:true above = device is back. Click Connect in the app.
echo  ok:false above  = still no response; unplug/replug the USB cable, or reboot.
echo.
echo  REMINDER: after recovery, check the exit flipper mirror is at position 1
echo            (the app self-check reports it).
pause
