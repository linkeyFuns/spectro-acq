@echo off
REM ============================================================
REM  FTDI USB Driver Pre-Install (Andor Shamrock / Zolix SR-500i)
REM  Right-click -> Run as administrator
REM ============================================================

REM ---- self elevate ----
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Requesting administrator privileges...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

set FTDI=C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\drivers\ftdi

echo.
echo [1/2] Installing FTDI bus driver (Shamrock / Zolix USB)...
pnputil /add-driver "%FTDI%\Shamrock USB drivers\ftdibus.inf" /install

echo.
echo [2/2] Installing DeVaSys USB-I2C/IO driver...
pnputil /add-driver "%FTDI%\Shamrock USB drivers\dev03edb.inf" /install

echo.
echo ============================================================
echo Done. Plug in the spectrometer USB cable now - Windows
echo should recognize it automatically as "Andor Technology
echo Shamrock" (or Zolix Instruments) in Device Manager.
echo ============================================================
pause
