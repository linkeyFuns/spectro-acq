@echo off
rem ===========================================================
rem  Repeatability test  (diagnose why peak intensity varies)
rem
rem  2026-09-27 finding: at 660 nm the peak read 16901 cps in the
rem  1 nm scan but only 5496 cps in the 0.5 nm scan (3.1x), while
rem  673 / 687 nm agreed within 10%. So it is NOT a global source
rem  drift - it is a point-specific reproducibility problem.
rem
rem  Two modes:
rem    1 = fix the wavelength and measure N times
rem        -> CV small  => counting chain (lamp+PMT+SR430) is stable
rem                        => the fault is WAVELENGTH POSITIONING
rem        -> CV large  => the counting chain itself drifts
rem    2 = ping-pong between WL and WL2, measure after returning
rem        -> CV small  => positioning is repeatable
rem        -> CV large  => positioning / mechanical backlash problem
rem
rem  *** IMPORTANT - FIX THE FIBRE FIRST ***
rem  The input fibre must be CLAMPED / on a holder, NOT hand-held.
rem  2026-09-27: the 3x peak-intensity spread was traced to the fibre
rem  being held by hand - every small tilt or angle change altered the
rem  coupling efficiency, so intensities were not reproducible. If the
rem  fibre is still hand-held, this test measures your hand, not the
rem  instrument.
rem
rem  Requires the daemon running and the PMT HV at the working point.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul

set "WL=660"
set "WL2=650"
set "N=15"

echo ===========================================================
echo  Repeatability test   (peak wavelength %WL% nm, %N% repeats)
echo -----------------------------------------------------------
echo   1 = fixed wavelength   (counting-chain stability)
echo   2 = ping-pong %WL% ^<-^> %WL2%  (positioning repeatability)
echo ===========================================================
echo.
set "CHOICE=1"
set /p "CHOICE=Choose 1 or 2 [default 1]: "

echo.
if "%CHOICE%"=="2" goto PINGPONG

echo  [mode 1] fixed wavelength %WL% nm, %N% repeats
echo.
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\repeat_test.py" %N% --wl=%WL%
goto END

:PINGPONG
echo  [mode 2] ping-pong %WL% ^<-^> %WL2% nm, %N% rounds
echo.
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\repeat_test.py" %N% --wl=%WL% --pingpong=%WL2%

:END
echo.
echo [done] press any key to close this window
pause >nul
