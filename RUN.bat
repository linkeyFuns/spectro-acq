@echo off
chcp 65001 >nul
rem ============================================================
rem  SpectroConsole launcher - one entry for all RUN_*.bat
rem  ASCII only + CRLF (CONTRIBUTING). Numbers never change.
rem ============================================================
setlocal
cd /d "%~dp0"

:menu
cls
echo ============================================================
echo   SpectroConsole  -  launcher
echo ============================================================
echo   Routine
echo     1. GUI (normal)
echo     2. GUI DEBUG (console stays open)
echo     3. Offline self-test (no instrument needed)
echo     4. Console (menu driven, instrument control)
echo   Scans / presets
echo    11. Baseline 250-800 nm (0.1 nm, auto grating)
echo    12. Scan 600-700 nm  step 0.5
echo    13. Scan 600-700 nm  step 1
echo    14. Scan 600-700 nm  step 2
echo    15. Scan 600-700 nm  step 5
echo    16. Plasma survey (standard)
echo    17. Plasma weak line (standard)
echo    18. Dark scan (standard conditions)
echo    19. Dark check 300-500 nm (BWTH=14 forced)
echo   Verification / hardware
echo    21. Scan speed test (real rig, 21 points)
echo    22. nrec accumulation verify
echo    23. Repeatability test
echo    24. AUX1 level test (multimeter)
echo    25. Grating / filter / chain check
echo    26. Filter-wheel UV sweep
echo    27. UV probe
echo    28. Scan guard (watchdog + safe shutdown)
echo    29. Mode A bench (external TTL, availability + perf)
echo   ------------------------------------------------------------
echo     0. exit
echo.
set "N="
set /p "N=Enter number: "
if not defined N goto menu
if "%N%"=="0" goto :eof
if "%N%"=="1" (call "%~dp0RUN_SPECTRO_GUI.bat" & goto menu)
if "%N%"=="2" (call "%~dp0RUN_SPECTRO_GUI_DEBUG.bat" & goto menu)
if "%N%"=="3" (call "%~dp0RUN_SCAN_SELFTEST.bat" & goto menu)
if "%N%"=="4" (call "%~dp0tools\runs\RUN_SPECTRO_CONSOLE.bat" & goto menu)
if "%N%"=="11" (call "%~dp0tools\runs\RUN_BASELINE_250_800.bat" & goto menu)
if "%N%"=="12" (call "%~dp0tools\runs\RUN_SCAN_600_700_step05.bat" & goto menu)
if "%N%"=="13" (call "%~dp0tools\runs\RUN_SCAN_600_700_step1.bat" & goto menu)
if "%N%"=="14" (call "%~dp0tools\runs\RUN_SCAN_600_700_step2.bat" & goto menu)
if "%N%"=="15" (call "%~dp0tools\runs\RUN_SCAN_600_700_step5.bat" & goto menu)
if "%N%"=="16" (call "%~dp0tools\runs\RUN_PLASMA_SURVEY_STD.bat" & goto menu)
if "%N%"=="17" (call "%~dp0tools\runs\RUN_PLASMA_WEAKLINE_STD.bat" & goto menu)
if "%N%"=="18" (call "%~dp0tools\runs\RUN_DARKSCAN_STD.bat" & goto menu)
if "%N%"=="19" (call "%~dp0tools\runs\RUN_DARKCHECK_300_500.bat" & goto menu)
if "%N%"=="21" (call "%~dp0tools\runs\RUN_SCAN_SPEEDTEST.bat" & goto menu)
if "%N%"=="22" (call "%~dp0tools\runs\RUN_NREC_VERIFY.bat" & goto menu)
if "%N%"=="23" (call "%~dp0tools\runs\RUN_REPEAT_TEST.bat" & goto menu)
if "%N%"=="24" (call "%~dp0tools\runs\RUN_AUX1_TEST.bat" & goto menu)
if "%N%"=="25" (call "%~dp0tools\runs\RUN_GRATING_FILTER_CHECK.bat" & goto menu)
if "%N%"=="26" (call "%~dp0tools\runs\RUN_FILTER_SWEEP.bat" & goto menu)
if "%N%"=="27" (call "%~dp0tools\runs\RUN_UV_PROBE.bat" & goto menu)
if "%N%"=="28" (call "%~dp0tools\runs\RUN_SCAN_GUARD.bat" & goto menu)
if "%N%"=="29" (call "%~dp0tools\runs\RUN_A_BENCH.bat" & goto menu)
echo.
echo   Unknown choice: %N%
%SystemRoot%\System32\ping.exe -n 3 127.0.0.1 >nul
goto menu
