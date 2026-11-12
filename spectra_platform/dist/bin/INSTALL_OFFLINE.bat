@echo off
REM Build the isolated environment from the bundled wheelhouse (offline).
REM Requirements: Python 3.13 64-bit installed; no network needed.
setlocal
cd /d "%~dp0.."
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PY="

where py >nul 2>nul && set "PY=py -3.13"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [FAIL] Python 3.13 64-bit not found in PATH.
  echo        Install Python 3.13 ^(64-bit^), then run this file again.
  echo        The core works with the standard library only; this step
  echo        is needed for plotting ^(matplotlib^).
  pause
  exit /b 1
)

%PY% -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize('P')==8 else 1)"
if errorlevel 1 (
  echo [FAIL] Found Python is not 3.13 64-bit. wheelhouse is cp313-win_amd64 only.
  %PY% -c "import sys,struct;print('       found:',sys.version.split()[0],struct.calcsize('P')*8,'bit')"
  pause
  exit /b 1
)

if exist "env\Scripts\python.exe" goto have_env
echo [1/3] creating env\ ...
%PY% -m venv env
if errorlevel 1 goto fail
:have_env

echo [2/3] installing from wheelhouse ^(offline^) ...
"env\Scripts\python.exe" -m pip install --no-index --find-links wheelhouse -r requirements.lock.txt
if errorlevel 1 goto fail

echo [3/3] self test ...
"env\Scripts\python.exe" selftest.py
if errorlevel 1 goto fail

echo.
echo DONE. Use bin\RUN_SELFTEST.bat for a quick check.
pause
exit /b 0

:fail
echo.
echo [FAIL] step failed, see messages above.
pause
exit /b 1
