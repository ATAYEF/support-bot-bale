@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

rem Publish the built SupportBot runtime tree and signed incremental manifest to GitHub.
rem Publishes update assets through the already authenticated Git client.

set "ROOT=%~dp0.."
set "PYTHON="
where py >nul 2>&1
if not errorlevel 1 set "PYTHON=py -3"
if not defined PYTHON (
  where python >nul 2>&1
  if not errorlevel 1 set "PYTHON=python"
)
if not defined PYTHON (
  echo [ERROR] Python 3 was not found. Publishing requires Python on the build machine.
  goto :error
)

set "DRY_RUN="
set "NO_PAUSE="
for %%A in (%*) do (
  if /i "%%~A"=="--dry-run" set "DRY_RUN=1"
  if /i "%%~A"=="--no-pause" set "NO_PAUSE=1"
)
set "VERSION="
for /f "tokens=2 delims== " %%V in ('findstr /c:"VERSION =" "%ROOT%\backend\version.py"') do set "VERSION=%%~V"
if not defined VERSION (
  echo [ERROR] Could not read VERSION from backend\version.py.
  goto :error
)
set "RUNTIME=%~dp0SupportBot"
if not exist "%RUNTIME%\SupportBot.exe" (
  echo [INFO] Runtime tree for version %VERSION% was not found. Building it now...
  call "%ROOT%\exe_build\build_exe.bat"
  if errorlevel 1 goto :error
)
if not exist "%RUNTIME%\SupportBot.exe" (
  echo [ERROR] Runtime tree was not created: %RUNTIME%
  echo [ERROR] Run exe_build\build_exe.bat and check the build output.
  goto :error
)
if not defined DRY_RUN (
  echo [1/5] Copying runtime files...
  robocopy "%RUNTIME%" "%ROOT%\updates" /MIR /XD data /XF .env .env.* bot_data.sqlite3 bot_data.sqlite3-shm bot_data.sqlite3-wal admin_settings.json llm_tokens.json admin_access.json history_archive.csv >nul
  if errorlevel 8 goto :error
  echo [2/5] Preparing signed manifest...
  %PYTHON% "%ROOT%\exe_build\publish_github.py" --git
  if errorlevel 1 goto :error
  copy /y "%~dp0manifest.json" "%ROOT%\updates\manifest.json" || goto :error
  pushd "%ROOT%"
  echo [3/5] Staging project changes and update files...
  git add -u
  git add -f updates
  if errorlevel 1 (popd & goto :error)
  git diff --cached --quiet
  if errorlevel 1 (
    echo [4/5] Committing changes...
    git commit -m "Publish SupportBot %VERSION% update"
    if errorlevel 1 (popd & goto :error)
  ) else (
    echo [4/5] No changes to commit.
  )
  call :push_with_retry
  if errorlevel 1 (popd & goto :error)
  popd
) else (
  %PYTHON% "%ROOT%\exe_build\publish_github.py" --dry-run
)
if errorlevel 1 goto :error

echo.
echo [OK] GitHub publish finished.
goto :success

:error
echo.
echo [ERROR] GitHub publish failed.
if not defined NO_PAUSE pause
exit /b 1

:success
if not defined NO_PAUSE pause
exit /b 0

:push_with_retry
set "PUSH_ATTEMPT=0"
:push_loop
set /a PUSH_ATTEMPT+=1
echo [5/5] Pushing to GitHub (attempt %PUSH_ATTEMPT%/3)...
git -c http.version=HTTP/1.1 push origin HEAD:claude-ui
if not errorlevel 1 exit /b 0
if %PUSH_ATTEMPT% GEQ 3 exit /b 1
echo [INFO] Push failed; retrying in 5 seconds...
timeout /t 5 /nobreak >nul
goto :push_loop
