@echo off
chcp 65001 >nul
title H3
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python not found. Install it first: https://www.python.org/downloads/
  pause
  exit /b 1
)
py -3 start.py
pause
