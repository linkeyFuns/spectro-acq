@echo off
REM Optional local UI (loopback only). Close this window to stop the server.
REM Browse root defaults to your home folder; paste any path in the box to add
REM files outside it. Override with: RUN_GUI.bat --root "D:\data"
setlocal
cd /d "%~dp0.."
if exist "env\Scripts\python.exe" (
  "env\Scripts\python.exe" -m spectra_ui --app --root "%USERPROFILE%" --out "%~dp0..\_ui_out" %*
) else (
  python -m spectra_ui --app --root "%USERPROFILE%" --out "%~dp0..\_ui_out" %*
)
echo.
pause
