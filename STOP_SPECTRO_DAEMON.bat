@echo off
cd /d "%~dp0."

echo.
echo  Stopping the spectrograph resident service...
echo  (it drops the HV to zero and releases the instrument)
echo.

"%~dp0py32\python.exe" -u "%~dp0py32\sp_daemon_stop.py"

echo.
echo  Press any key to close this window.
pause >nul
