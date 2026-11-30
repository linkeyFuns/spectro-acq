@echo off
REM ============================================================
REM  Desktop launcher: NO console window.
REM  Stop the program from the tray icon (right click -> Exit).
REM  For troubleshooting, use RUN_GUI.bat instead: it keeps a
REM  console window open and prints the URL.
REM
REM  Optional: RUN_APP.bat --root "D:\data"
REM ============================================================
setlocal
cd /d "%~dp0.."

if exist "env\Scripts\pythonw.exe" goto haveenv
where pythonw >nul 2>nul
if errorlevel 1 goto noenv

start "" pythonw -m spectra_ui --app --tray --root "%USERPROFILE%" --out "%~dp0..\_ui_out" %*
exit /b 0

:haveenv
start "" "env\Scripts\pythonw.exe" -m spectra_ui --app --tray --root "%USERPROFILE%" --out "%~dp0..\_ui_out" %*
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
