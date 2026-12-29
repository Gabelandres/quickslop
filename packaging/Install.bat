@echo off
title Quickslop requirements
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
echo.
if not defined QUICKSLOP_UNATTENDED pause
