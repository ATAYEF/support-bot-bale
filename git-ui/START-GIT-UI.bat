@echo off
rem ============================================
rem  Bale Git UI - double-click to start
rem ============================================
chcp 65001 >nul
title Bale Git Yar
cd /d "%~dp0"

where python >nul 2>nul
if %errorlevel%==0 (
  python git_ui.py --port 8790
  goto :end
)

where py >nul 2>nul
if %errorlevel%==0 (
  py -3 git_ui.py --port 8790
  goto :end
)

echo.
echo  Python was not found on this computer.
echo  The SupportBot runs on Python, so Python is probably installed
echo  but not in PATH. Please run the bot's run.bat once, or install
echo  Python from:  https://www.python.org/downloads/
echo.
pause

:end
pause
