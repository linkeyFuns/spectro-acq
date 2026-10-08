@echo off
rem ===========================================================
rem  Spectrograph GUI launcher
rem  NOTE: ASCII only. Chinese text inside a .bat breaks cmd's
rem        parser (it mis-decodes UTF-8) and produces garbage.
rem  1) start GUI silently with pythonw
rem  2) if no startup heartbeat within 6 s, rerun with console
rem     so the error stays visible instead of flashing away
rem ===========================================================
chcp 437 >nul
cd /d "%~dp0."
set "PYTHONUTF8=1"
rem clear inherited PYTHON* so a 32-bit path can never poison the 64-bit GUI
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONIOENCODING=utf-8"
set "PYW=C:\Users\15418\AppData\Local\Programs\Python\Python313\pythonw.exe"
set "PY=C:\Users\15418\AppData\Local\Programs\Python\Python313\python.exe"
set "HB=%~dp0gui_heartbeat.txt"

if not exist "%PYW%" goto nopython
if not exist "%PY%" goto nopython

if exist "%HB%" del /q "%HB%" >nul 2>&1
start "" "%PYW%" "%~dp0sp_gui.py"

rem wait 6 seconds for the startup heartbeat
%SystemRoot%\System32\ping.exe -n 7 127.0.0.1 >nul
if exist "%HB%" exit /b 0

echo.
echo ===========================================================
echo  GUI did NOT start - detailed error below
echo ===========================================================
echo.
"%PY%" -u "%~dp0sp_gui.py"
echo.
echo (send a screenshot of this window; log: fatal_YYYYMMDD.log in the log folder)
pause
exit /b 1

:nopython
echo.
echo ===========================================================
echo  Python interpreter not found:
echo  %PYW%
echo ===========================================================
pause
exit /b 1
