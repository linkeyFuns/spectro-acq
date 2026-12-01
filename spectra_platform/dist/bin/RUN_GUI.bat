@echo off
REM Optional local UI (loopback only). Close this window to stop the server.
REM Browse root defaults to your home folder; paste any path in the box to add
REM files outside it. Override with: RUN_GUI.bat --root "D:\data"
REM Drag files onto this icon as well; the console shows what happened.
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
if exist "env\Scripts\python.exe" (
  "env\Scripts\python.exe" -m spectra_ui --app --root "%USERPROFILE%" --out "%OUTDIR%" %*
) else (
  python -m spectra_ui --app --root "%USERPROFILE%" --out "%OUTDIR%" %*
)
echo.
pause
