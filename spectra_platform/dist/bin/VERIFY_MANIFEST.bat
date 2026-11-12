@echo off
REM Verify every file against MANIFEST.sha256 (missing / changed / extra).
setlocal
cd /d "%~dp0.."
if exist "env\Scripts\python.exe" (
  "env\Scripts\python.exe" verify_manifest.py
) else (
  python verify_manifest.py
)
echo.
pause
