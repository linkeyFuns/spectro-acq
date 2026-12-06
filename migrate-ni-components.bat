@echo off
setlocal
title Migrate NI Components  (Administrator required)
echo ============================================================
echo   NI Component Migration   (32-bit components)
echo   FROM : Desktop\此电脑   ^(old, inside OneDrive^)
echo   TO   : C:\National Instruments   ^(already copied^)
echo ============================================================
echo.
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo [ERROR] Administrator rights required.
  echo         Right-click this file, choose "Run as administrator".
  pause
  exit /b 1
)
echo [OK] Administrator confirmed.
echo.
echo [1/5] Stopping NI services ...
net stop "mxssvr" /y >nul 2>&1 && echo    stopped: mxssvr || echo    skipped: mxssvr
net stop "NIApplicationWebServer" /y >nul 2>&1 && echo    stopped: NIApplicationWebServer || echo    skipped: NIApplicationWebServer
net stop "NIDomainService" /y >nul 2>&1 && echo    stopped: NIDomainService || echo    skipped: NIDomainService
net stop "nimDNSResponder" /y >nul 2>&1 && echo    stopped: nimDNSResponder || echo    skipped: nimDNSResponder
net stop "NINetworkDiscovery" /y >nul 2>&1 && echo    stopped: NINetworkDiscovery || echo    skipped: NINetworkDiscovery
echo.
echo [2/5] Terminating leftover NI processes ...
taskkill /F /IM nimxs.exe >nul 2>&1 && echo    killed: nimxs.exe
taskkill /F /IM nidmsrv.exe >nul 2>&1 && echo    killed: nidmsrv.exe
taskkill /F /IM nimdnsResponder.exe >nul 2>&1 && echo    killed: nimdnsResponder.exe
taskkill /F /IM ApplicationWebServer.exe >nul 2>&1 && echo    killed: ApplicationWebServer.exe
taskkill /F /IM niDiscSvc.exe >nul 2>&1 && echo    killed: niDiscSvc.exe
taskkill /F /IM nierserver.exe >nul 2>&1 && echo    killed: nierserver.exe
timeout /t 3 >nul
echo.
echo [3/5] Updating registry (170 values -> C:\National Instruments) ...
if not exist "%~dp0fix-ni-registry.reg" echo    [INFO] fix-ni-registry.reg not shipped with the repo - copy it here first.
reg import "%~dp0fix-ni-registry.reg" >nul 2>&1
if %errorlevel% neq 0 (
  echo    [WARN] reg import failed. Please double-click fix-ni-registry.reg manually.
) else (
  echo    registry updated.
)
echo.
echo [4/5] Deleting old folder on Desktop ...
if exist "C:\Users\15418\OneDrive\Desktop\此电脑" (
  rd /s /q "C:\Users\15418\OneDrive\Desktop\此电脑"
)
if exist "C:\Users\15418\OneDrive\Desktop\此电脑" (
  echo    [WARN] still exists - some files are locked. Reboot and run this again.
) else (
  echo    deleted.
)
echo.
echo [5/5] Verify:
reg query "HKLM\SOFTWARE\WOW6432Node\National Instruments\Common\Installer" /v NIDIR
echo   expected: C:\National Instruments\
echo.
echo ------------------------------------------------------------
echo  Done. Please test: double-click the LabVIEW program exe.
echo ------------------------------------------------------------
pause
