@echo off
chcp 65001 >nul
rem ============================================================
rem  Mode A (external TTL) bench: availability + performance
rem  Human must: external TTL to TRIGGER, AUX1 loop removed,
rem  HV on panel (Local), lamp on, daemon already started.
rem  Switches TRLV=+1.5 / RISING EDGE, then restores mode B.
rem ============================================================
setlocal
cd /d "%~dp0..\.."
echo.
echo   Mode A bench - it will:
echo     1) read current SR430 state
echo     2) switch to TRLV=+1.5 V / rising edge + mode A
echo     3) run availability checks (asks you twice to toggle the source)
echo     4) run performance groups (auto: STD at 1 Hz, HF above 3 Hz)
echo     5) restore mode B (TRLV=-0.2 / falling edge)
echo.
set "HZ=1"
set /p "HZ=Trigger frequency in Hz [1]: "
if "%HZ%"=="" set "HZ=1"
echo.
pause
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\trigA_bench.py" --hz %HZ% %*
echo.
pause
