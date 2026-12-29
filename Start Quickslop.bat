@echo off
title Quickslop
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PY="
py -3 -c "" >nul 2>nul && set "PY=py -3"
python -c "" >nul 2>nul && set "PY=python"
if exist "python\python.exe" set "PY=python\python.exe"
if not defined PY (
  echo Quickslop needs Python 3.10 or newer. Get it from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" while installing. Then start Quickslop again.
  pause
  exit /b 1
)
%PY% -B launch.py
if errorlevel 1 pause
