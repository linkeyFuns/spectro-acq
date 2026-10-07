@echo off
rem ===========================================================
rem  Spectrograph GUI - DEBUG mode  (ASCII only)
rem  Keeps this console window open so every log line and every
rem  traceback is visible. Use this when the normal launcher
rem  fails, then send a screenshot.
rem ===========================================================
chcp 437 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONIOENCODING=utf-8"
set "PY=C:\Users\15418\AppData\Local\Programs\Python\Python313\python.exe"

if not exist "%PY%" (
  echo Python not found: %PY%
  pause
  exit /b 1
)

echo ===========================================================
echo  DEBUG mode - GUI output appears in this window
echo  Closing this window closes the GUI
echo ===========================================================
echo.
"%PY%" -u "%~dp0sp_gui.py"
echo.
echo ===========================================================
echo  GUI exited (code %ERRORLEVEL%)
echo  If a traceback is shown above, send a screenshot.
echo ===========================================================
pause
