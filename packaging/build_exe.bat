@echo off
setlocal
rem go to the project root (this file lives in packaging\)
cd /d "%~dp0\.."

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")

echo [1/2] Installing requirements and PyInstaller...
%PY% -m pip install -r config\requirements.txt pyinstaller
if errorlevel 1 goto :fail

echo [2/2] Building SupportBot.exe ...
%PY% packaging\build_exe.py
if errorlevel 1 goto :fail

echo.
echo Build finished: packaging\dist\SupportBot.exe
echo To run it, use a separate folder that also contains main.py, backend\, ui\, data\ and .env
pause
exit /b 0

:fail
echo.
echo Build failed. Check the messages above.
pause
exit /b 1
