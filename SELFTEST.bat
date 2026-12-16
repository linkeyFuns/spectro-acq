@echo off
rem ============================================================
rem  HiPIMS spectrometer - one-click self test (DEVELOPMENT tree)
rem
rem  NOTHING IS TOUCHED ON THE INSTRUMENT. Every step runs against
rem  a fake instrument, so this is safe to run at any time.
rem
rem  Steps:
rem    [1/8] GUI style        no hardcoded fonts / colors / sizes
rem    [2/8] GUI smoke test   builds the real UI headless
rem    [3/8] Log levels       three-tier color classification
rem    [4/8] Curve text       tick/label geometry (imports real sp_gui)
rem    [5/8] GUI text rules   no Markdown ** in UI copy, font-size whitelist
rem    [6/8] Backend dry run  all cases, fake instrument
rem    [7/8] Package manifest copy list + import closure completeness
rem    [8/8] Package drift    release package vs current sources
rem    [9/9] Version sync      VERSION / CHANGELOG / history
rem
rem  Steps 1-5 need a 64-bit Python WITH tkinter; steps 6-8 use the
rem  bundled 32-bit interpreter.
rem
rem  bundled 32-bit interpreter for the backend.
rem  Lookup order: SPECTRO_PY env var -> runtime_python.txt -> common paths
rem
rem  ASCII only (cmd mangles UTF-8). CRLF line endings.
rem ============================================================
chcp 437 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PY="

if not defined SPECTRO_PY goto nosp
if not exist "%SPECTRO_PY%" goto nosp
set "PY=%SPECTRO_PY%"
:nosp

if defined PY goto havepy
if not exist "%~dp0runtime_python.txt" goto noruntxt
for /f "usebackq delims=" %%P in ("%~dp0runtime_python.txt") do if not defined PY set "PY=%%P"
:noruntxt

if defined PY goto havepy
for %%P in (
  "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
  "%LOCALAPPDATA%\Programs\Python\Python310\python.exe"
  "C:\Python313\python.exe"
  "C:\Python312\python.exe"
  "C:\Program Files\Python313\python.exe"
) do if not defined PY if exist "%%~P" set "PY=%%~P"

if defined PY goto havepy
for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%~P"

if defined PY goto havepy
echo.
echo [FAIL] No 64-bit Python found.
echo        Set SPECTRO_PY to your python.exe, or create runtime_python.txt
echo        with the full path on the first line.
echo        Get one from python.org (full installer, tick "tcl/tk and IDLE").
goto end

:havepy
"%PY%" -c "import tkinter" >nul 2>&1
if errorlevel 1 goto notk
goto run

:notk
echo.
echo [FAIL] This Python has no tkinter, so GUI steps cannot run:
echo        %PY%
echo        Reinstall Python and tick "tcl/tk and IDLE", or set SPECTRO_PY
echo        to a Python that has it.
goto end

:run
set "FAIL=0"
echo ============================================================
echo  Self test (offline - no instrument touched)
echo  Python: %PY%
echo ============================================================
echo.

echo [1/8] GUI style (no hardcoded fonts / colors)
"%PY%" "%~dp0tools\check_gui_style.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [2/8] GUI smoke test (builds the real UI headless)
"%PY%" "%~dp0tools\gui_smoke_test.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [3/8] Log levels and colors
"%PY%" "%~dp0tools\log_verify.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [4/8] Curve text geometry (tick / label overlap, imports real sp_gui)
"%PY%" "%~dp0tools\check_curve_text.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [5/8] GUI style / text rules (fonts, colors, no Markdown in UI)
"%PY%" "%~dp0tools\check_gui_style.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [6/8] Backend dry run (all cases, fake instrument)
"%~dp0py32\python.exe" -u "%~dp0tools\scan_dry_run.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [7/8] Package manifest completeness (copy list + import closure)
"%~dp0py32\python.exe" "%~dp0tools\build_dist.py" --check-only
if errorlevel 1 set "FAIL=1"

echo.
echo [8/8] Package drift (release package vs current sources)
"%~dp0py32\python.exe" "%~dp0tools\check_dist_drift.py"
if errorlevel 1 set "FAIL=1"

echo.
echo [9/9] Version sync (VERSION / CHANGELOG / history)
"%~dp0py32\python.exe" "%~dp0tools\check_version_sync.py"
if errorlevel 1 set "FAIL=1"

echo.
echo ============================================================
if "%FAIL%"=="0" goto allok
echo  [FAIL] at least one check failed - read the output above
goto end

:allok
echo  [OK] ALL PASSED

:end
echo ============================================================
echo.
pause
