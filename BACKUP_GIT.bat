@echo off
chcp 65001 >nul
rem ===========================================================
rem  Git mirror backup   (LOCAL ONLY - deliberately no cloud)
rem
rem  Why this exists: the repo has NO remote. One disk = one copy.
rem  If the C: drive dies, every commit and every version tag goes with
rem  it. This copies the full history to D:\spectro-git-backup as a
rem  bare mirror, so any tagged version can still be checked out.
rem
rem  Safety: read-only against the dev tree. It never checks out,
rem  never modifies a source file, never talks to the instrument.
rem  Run it any time - cheapest is right before you hand a build over.
rem
rem  Restore:  git clone D:\spectro-git-backup\instrument.git  <where>
rem
rem  Created 2026-10-21.
rem ===========================================================
setlocal

set SRC=%~dp0
if "%SRC:~-1%"=="\" set SRC=%SRC:~0,-1%
set DST=D:\spectro-git-backup

if not exist "%DST%" mkdir "%DST%"

echo.
echo [1/3] instrument end  (sp_gui.py / py32 / tools / docs / tests)
if exist "%DST%\instrument.git" goto upd_inst
git clone --mirror "%SRC%" "%DST%\instrument.git"
goto done_inst
:upd_inst
git -C "%DST%\instrument.git" remote update --prune
:done_inst

echo.
echo [2/3] LabVIEW original program  (LAB_work)
if exist "%DST%\lab_work.git" goto upd_lab
git clone --mirror "%SRC%\LAB_work" "%DST%\lab_work.git"
goto done_lab
:upd_lab
git -C "%DST%\lab_work.git" remote update --prune
:done_lab

echo.
echo [3/3] measured data that is NOT in git  (calibration / dark baseline /
echo         field snapshots / operation log)  -- see tools\backup_runtime_data.py
"%SRC%\py32\python.exe" "%SRC%\tools\backup_runtime_data.py"

echo.
echo -----------------------------------------------------------
echo   backup HEAD :
git -C "%DST%\instrument.git" rev-parse --short HEAD
echo   dev tree    :
git -C "%SRC%" rev-parse --short HEAD
rem Newest tag kept in the backup. Do NOT count tags with "find" here:
rem when this runs from a shell whose PATH has GNU find first, the
rem Windows "find /c /v """ idiom silently becomes a whole-disk walk.
echo   newest tag  :
git -C "%DST%\instrument.git" describe --tags --abbrev=0
echo -----------------------------------------------------------
echo.
echo NOTE 1: uncommitted edits are NOT in the git mirror.
echo         Run "git status" in the dev tree to see what is loose.
echo NOTE 2: calibration / dark baseline / field snapshots are gitignored
echo         on purpose (a "git checkout" must never roll back a measured
echo         calibration over a newer one). Step [3/3] above covers them.
echo NOTE 3: the build folder and the 32-bit interpreter are still only on
echo         the USB stick - rebuild with  py32\python.exe tools\build_dist.py
endlocal
pause
