@echo off
rem ===========================================================
rem  Grating / Filter / Chain  verification   (2026-09-27)
rem
rem  Why: every 600-700 nm scan so far ran on GRATING 1
rem  (blaze 300 nm) - the worst choice for that band.  G2
rem  (blaze 850 nm) should give about 2x more signal, but that
rem  is a MODEL estimate: this tool measures it.
rem
rem  Menu
rem    1 = two-grating comparison at 660 nm   (about 3 min)
rem    2 = filter-wheel position ID           (about 3 min)
rem    3 = trigger / counting chain check     (about 30 s)
rem    4 = AUX1 level test - needs a DMM     (about 10 s)
rem
rem  Options 1 and 2 do a PRE-CHECK first: if there is no
rem  counting at all they stop and run the chain check instead
rem  of handing you a meaningless "0 vs 0" comparison.
rem
rem  BEFORE YOU START:
rem    - Daemon running (RUN_SPECTRO_GUI.bat)
rem    - PMT high voltage at -1000 V
rem    - Light source stable, fibre CLAMPED (not hand-held)
rem
rem  NOTE: options 1 and 2 drive the grating / filter motors
rem  (56-62 s per grating switch). Noises are normal.
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul

echo ===========================================================
echo  Grating / Filter / Chain  verification
echo -----------------------------------------------------------
echo   1 = two-grating comparison (660 nm)      about 3 min
echo   2 = filter-wheel position ID             about 3 min
echo   3 = trigger / counting chain check       about 30 s
echo   4 = AUX1 level test (needs a multimeter) about 10 s
echo ===========================================================
echo.
echo  If you get "no counting" anywhere, run 3 first.
echo.
set "CHOICE=1"
set /p "CHOICE=Choose 1 / 2 / 3 / 4 [default 1]: "

echo.
if "%CHOICE%"=="2" goto FILTER
if "%CHOICE%"=="3" goto CHAIN
if "%CHOICE%"=="4" goto AUX1

echo  [1] two-grating comparison at 660 nm ...
echo.
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\grating_filter_check.py" --mode=grating --wl=660 --n=3
goto END

:FILTER
echo  [2] filter-wheel position ID (UV 300 nm vs visible 600 nm) ...
echo.
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\grating_filter_check.py" --mode=filter --uv=300 --vis=600 --n=2
goto END

:CHAIN
echo  [3] trigger / counting chain check ...
echo.
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 300 chain
goto END

:AUX1
echo  [4] AUX1 level test - get a multimeter ready ...
echo     Black probe on the BNC shell, red probe on the centre pin,
echo     measure AUX1 on the SR430 REAR panel.
echo.
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\sp_client.py" --timeout 120 aux1test
goto END

:END
echo.
echo [done] press any key to close this window
pause >nul
