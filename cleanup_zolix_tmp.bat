@echo off
rem Clean up the temporary extraction folder of the Andor SDK package.
rem The source zip stays on the Desktop, so nothing is lost.
set "T=C:\Users\15418\WorkBuddy\2026-09-09-10-02-24\_zolix_pkg"
if not exist "%T%" (
  echo Nothing to clean.
  pause
  exit /b 0
)
rd /s /q "%T%"
if exist "%T%" (
  echo FAILED - some program may be using this folder.
) else (
  echo Done. About 750 MB freed.
)
pause
