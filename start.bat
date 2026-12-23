@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY=python"
"%PY%" -c "import sys" >nul 2>nul
if errorlevel 1 set "PY=py -3"
%PY% run.py %*
echo.
pause
