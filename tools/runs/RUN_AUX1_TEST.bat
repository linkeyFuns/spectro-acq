@echo off
rem ===========================================================
rem  AUX1 level test with a multimeter   (2026-09-27)
rem
rem  What: drives SR430 AUX1 between +5 V and -5 V about once a
rem  second for ~8 s, so you can measure it with a DMM and tell
rem  whether the trigger source actually outputs an edge.
rem
rem  How to measure (DMM on DC 20 V):
rem    black probe -> BNC shell (ground)
rem    red   probe -> BNC centre pin (AUX1 output)
rem
rem  Reading:
rem    needle swings +/-5 V  -> AUX1 OK, fault is the BNC jumper
rem                             or the TRIGGER input
rem    needle never moves    -> AUX1 output is dead (or no SR430)
rem
rem  BEFORE YOU START:
rem    - daemon running, and RESTARTED after 2026-09-27
rem      (aux1test is a new command; the old daemon does not know it)
rem ===========================================================
cd /d "%~dp0..\.."
set "PYTHONPATH="
set "PYTHONHOME="
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul

"%~dp0..\..\py32\python.exe" -u "%~dp0..\..\tools\aux1_test.py"
echo.
pause
