@echo off
rem ============================================================
rem  USB link maintenance for Shamrock SR-500i
rem  1) export current FTDI driver package (rollback copy)
rem  2) disable USB selective suspend (AC + DC)
rem  Run as Administrator. All commands use absolute paths.
rem ============================================================
setlocal
chcp 65001 >nul
set "ROOT=%~dp0"
set "BACKDIR=%ROOT%driver_backup_20260922"

echo ============================================================
echo  Step 0  Admin check
echo ============================================================
%SystemRoot%\System32\fltmc.exe >nul 2>&1
if errorlevel 1 (
  echo  [X] Not elevated. Right-click this file -^> "Run as administrator".
  echo.
  pause
  exit /b 1
)
echo  [OK] Running elevated.

echo.
echo ============================================================
echo  Step 1  Export current driver package (rollback copy)
echo ============================================================
if not exist "%BACKDIR%" %SystemRoot%\System32\mkdir.exe "%BACKDIR%"
%SystemRoot%\System32\pnputil.exe /export-driver oem249.inf "%BACKDIR%"
echo.
echo  Files:
%SystemRoot%\System32\dir.exe /b "%BACKDIR%"
echo  [i] Rollback: Device Manager -^> device -^> Update driver -^> Browse to this folder.

echo.
echo ============================================================
echo  Step 2  Ensure USB selective suspend is disabled (AC + DC)
echo           (already done in-session 2026-09-22; idempotent, safe to rerun)
echo ============================================================
set "SUBUSB=2a737441-1930-4402-8d77-b2bebba308a3"
set "USBSUSP=48e6b7a6-50f5-4782-a5d4-53bb8f07e226"
%SystemRoot%\System32\powercfg.exe /setacvalueindex SCHEME_CURRENT %SUBUSB% %USBSUSP% 0
%SystemRoot%\System32\powercfg.exe /setdcvalueindex SCHEME_CURRENT %SUBUSB% %USBSUSP% 0
%SystemRoot%\System32\powercfg.exe /setactive SCHEME_CURRENT
echo.
echo  Verify (both indexes should now read 0x00000000):
%SystemRoot%\System32\powercfg.exe /query SCHEME_CURRENT %SUBUSB% | %SystemRoot%\System32\findstr.exe /i "48e6b7a6 0x00000000"

echo.
echo ============================================================
echo  Done. Next: install FTDI CDM 2.12.28 (see the guide md in this folder)
echo ============================================================
pause
