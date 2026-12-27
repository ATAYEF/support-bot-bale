@echo off
setlocal
cd /d "%~dp0.."
where py >nul 2>&1
if errorlevel 1 (
  echo Python 3 is required only on the build machine.
  exit /b 1
)
py -3 -m pip install -r config\requirements.txt pyinstaller==6.11.1
if errorlevel 1 exit /b 1
py -3 exe_build\build_exe.py
if errorlevel 1 exit /b 1
echo Output: github_publish\SupportBot\SupportBot.exe
