@echo off
REM One-click install: copy the package to the user Programs folder (LOCALAPPDATA),
REM build the offline venv from wheelhouse, and create Desktop + Start Menu
REM shortcuts. No administrator rights needed.
REM
REM Uninstall: Uninstall.bat inside the install folder (output files are kept).
setlocal
cd /d "%~dp0.."

set "PY="
where py >nul 2>nul && set "PY=py -3.13"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY goto nopy

%PY% install_app.py %*
if errorlevel 1 goto fail
pause
exit /b 0

:nopy
echo.
echo   Cannot install: no Python found in PATH.
echo   Install Python 3.13 ^(64-bit^) first, then run this file again.
echo   The program itself needs no third-party package to run; the installer
echo   only uses Python to rebuild the venv from wheelhouse.
pause
exit /b 1

:fail
echo.
echo [FAIL] install step failed, see messages above.
pause
exit /b 1
