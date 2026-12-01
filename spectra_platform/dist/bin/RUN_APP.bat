@echo off
REM ============================================================
REM  Desktop launcher: NO console window.
REM  Stop the program from the tray icon (right click -> Exit).
REM  For troubleshooting, use RUN_GUI.bat instead: it keeps a
REM  console window open and prints the URL.
REM
REM  Optional: RUN_APP.bat --root "D:\data"
REM  Drag files or folders onto this icon: Windows passes their real
REM  paths, so they are queued and processed immediately.
REM ============================================================
setlocal
REM Run from bin\ of a package, or from dist\bin\ of a source checkout: pick the folder that actually contains spectra_ui\.
set "ROOT=%~dp0.."
if not exist "%ROOT%\spectra_ui" if exist "%~dp0..\..\spectra_ui" set "ROOT=%~dp0..\.."
cd /d "%ROOT%"
REM Outputs go under %LOCALAPPDATA%, never inside the program folder:
REM an install under Program Files is read-only, and the failure would
REM show up as a PermissionError on the very first run.
set "OUTDIR=%LOCALAPPDATA%\SpectraPlatform\out"
if not defined LOCALAPPDATA set "OUTDIR=%~dp0..\_ui_out"

if exist "env\Scripts\pythonw.exe" goto haveenv
where pythonw >nul 2>nul
if errorlevel 1 goto noenv

start "" pythonw -m spectra_ui --app --tray --root "%USERPROFILE%" --out "%OUTDIR%" %*
exit /b 0

:haveenv
start "" "env\Scripts\pythonw.exe" -m spectra_ui --app --tray --root "%USERPROFILE%" --out "%OUTDIR%" %*
exit /b 0

:noenv
echo.
echo   Cannot start: no embedded Python found.
echo   Expected:  env\Scripts\pythonw.exe
echo.
echo   Run bin\INSTALL_OFFLINE.bat first (it installs from
echo   wheelhouse\ without network access), then try again.
echo.
pause
exit /b 1
