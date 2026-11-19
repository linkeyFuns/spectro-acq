@echo off
rem ===========================================================
rem  Spectrograph console (menu driven)  - ASCII only
rem  NOTE: the Python program itself is UTF-8; we set the code
rem        page to 65001 so its Chinese output renders correctly.
rem        Only this .bat file must stay ASCII.
rem ===========================================================
chcp 65001 >nul
cd /d "%~dp0..\.."
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
title Spectro Console
"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\py32\spectro_console.py"
echo.
echo [done] press any key to close this window
pause >nul
