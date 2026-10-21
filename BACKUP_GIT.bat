@echo off
rem ===========================================================
rem  Git mirror backup   (LOCAL ONLY - deliberately no cloud)
rem
rem  Why this exists: the repo has NO remote. One disk = one copy.
rem  If the C: drive dies, 81 commits + 46 version tags go with it.
rem  This copies the full history to D:\spectro-git-backup as a
rem  bare mirror, so every version can still be checked out.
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
echo [1/2] instrument end  (sp_gui.py / py32 / tools / docs / tests)
if exist "%DST%\instrument.git" goto upd_inst
git clone --mirror "%SRC%" "%DST%\instrument.git"
goto done_inst
:upd_inst
git -C "%DST%\instrument.git" remote update --prune
:done_inst

echo.
echo [2/2] LabVIEW original program  (LAB_work)
if exist "%DST%\lab_work.git" goto upd_lab
git clone --mirror "%SRC%\LAB_work" "%DST%\lab_work.git"
goto done_lab
:upd_lab
git -C "%DST%\lab_work.git" remote update --prune
:done_lab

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
echo NOTE 1: uncommitted edits are NOT in the backup.
echo         Run "git status" in the dev tree to see what is loose.
echo NOTE 2: the build folder, the 32-bit interpreter and the
echo         field-data snapshots are gitignored on purpose, so
echo         they are NOT covered here. Keep those on the USB stick.
endlocal
pause
