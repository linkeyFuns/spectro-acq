@echo off
rem ============================================================
rem  SpectroConsole - one-click release to the industrial PC
rem  (dev machine side)
rem
rem  Prereqs: direct ethernet cable to the target PC;
rem           dev adapter "Ethernet" = 192.168.1.10/24;
rem           inbound rule "Spectro Ops HTTP 8000"
rem           (RemoteAddress=192.168.1.2) already exists.
rem
rem  Steps: build package -> make final.zip -> start HTTP server
rem         -> print the one-liner for the industrial PC
rem
rem  NOTE: this file is intentionally ASCII-only and CRLF.
rem        Chinese text in a .bat gets mangled by cmd (GBK) and
rem        breaks parsing. Do not add Chinese here.
rem ============================================================
setlocal
cd /d "%~dp0"

set "PY32=%~dp0py32\python.exe"
set "SYS=C:\Users\15418\AppData\Local\Programs\Python\Python313\python.exe"
set "PORT=8000"

if not exist "%PY32%" (
    echo [FAIL] bundled python not found: %PY32%
    goto :end
)
if not exist "tools\build_dist.py" (
    echo [FAIL] tools\build_dist.py not found - wrong folder?
    goto :end
)
if not exist "_deploy\make_zip.py" (
    echo [FAIL] _deploy\make_zip.py not found
    goto :end
)
if not exist "_deploy\serve.py" (
    echo [FAIL] _deploy\serve.py not found
    goto :end
)
if not exist "%SYS%" (
    echo [FAIL] system python not found: %SYS%
    goto :end
)

echo [1/3] Building package (tools\build_dist.py) ...
"%PY32%" tools\build_dist.py
if errorlevel 1 (
    echo [FAIL] build failed - see output above
    goto :end
)

echo.
echo [2/3] Packing final.zip (_deploy\make_zip.py) ...
"%PY32%" _deploy\make_zip.py
if errorlevel 1 (
    echo [FAIL] packaging failed - see output above
    goto :end
)

echo.
echo [3/3] Starting HTTP server on port %PORT% ...
start "SpectroReleaseServer" "%SYS%" _deploy\serve.py

echo.
echo ============================================================
echo  On the industrial PC:
echo    1) Make sure HV is OFF and the old service is stopped
echo       (double-click STOP_SERVICE.bat in the old folder).
echo    2) Paste this single line:
echo ------------------------------------------------------------
echo  $wc=New-Object Net.WebClient; $wc.Proxy=$null; $wc.Encoding=[System.Text.Encoding]::UTF8; iex $wc.DownloadString('http://192.168.1.10:%PORT%/deploy.ps1')
echo ------------------------------------------------------------
echo  The server runs in its own window named "SpectroReleaseServer".
echo  Close that window when the deployment is done.
echo ============================================================

:end
echo.
pause
endlocal
