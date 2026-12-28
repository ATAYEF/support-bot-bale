@echo off
setlocal
cd /d "%~dp0"

rem In the development folder, run the current source so UI/backend changes are visible immediately.
if exist "%~dp0main.py" goto source_run

if exist "%~dp0SupportBot.exe" (
    set "SUPPORTBOT_DATA_DIR=%~dp0"
    start "SupportBot" "%~dp0SupportBot.exe"
    exit /b 0
)

set "PYTHON="

where py >nul 2>&1
if not errorlevel 1 set "PYTHON=py -3"
if not defined PYTHON (
    where python >nul 2>&1
    if not errorlevel 1 set "PYTHON=python"
)

if not defined PYTHON (
    echo [ERROR] Python 3 was not found.
    echo Install Python from https://www.python.org/downloads/ and enable "Add Python to PATH".
    goto :error
)

echo Checking required package: requests
%PYTHON% -c "import requests" >nul 2>&1
if errorlevel 1 (
    echo requests is not installed. Installing it now...
    %PYTHON% -m pip install --user -r "%~dp0config\requirements.txt"
    if errorlevel 1 (
        echo [ERROR] Could not install requests.
        goto :error
    )
)

echo Starting main.py ... (auto-restart on crash; close this window or press Ctrl+C twice to stop)
:source_run
if not defined PYTHON (
    where py >nul 2>&1
    if not errorlevel 1 set "PYTHON=py -3"
    if not defined PYTHON (
        where python >nul 2>&1
        if not errorlevel 1 set "PYTHON=python"
    )
)
if not defined PYTHON goto error
:run
%PYTHON% "%~dp0main.py"
if not errorlevel 1 goto :stopped
echo.
echo [WARN] The bot exited with an error. Restarting in 10 seconds...
timeout /t 10 /nobreak >nul
goto :run
:stopped

exit /b 0

:error
echo.
echo The program could not start or stopped with an error.
echo Review the messages above, then press any key to close this window.
pause >nul
exit /b 1
