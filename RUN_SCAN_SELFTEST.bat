@echo off
rem ===========================================================
rem  Wavelength scan self-test  (OFFLINE, no instrument needed)
rem  Runs tools\scan_dry_run.py, SHOWS the result, SAVES it to
rem  _selftest_out.txt, then keeps the window open.
rem
rem  Expect: "ALL PASSED (10 cases)" and exit code 0.
rem ===========================================================
cd /d "%~dp0."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul

echo ===========================================================
echo  Wavelength scan self-test (offline / no instrument)
echo ===========================================================
echo.

"%~dp0py32\python.exe" -u "%~dp0tools\scan_dry_run.py" > "%~dp0_selftest_out.txt" 2>&1
set "RC=%ERRORLEVEL%"
type "%~dp0_selftest_out.txt"

echo.
echo -----------------------------------------------------------
if "%RC%"=="0" (
  echo  [OK] all self-test cases passed
) else (
  echo  [FAIL] self-test failed - exit code %RC%
)
echo  full output saved to _selftest_out.txt
echo -----------------------------------------------------------
echo.
pause
