@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

rem Publish the built SupportBot package (ZIP + signed manifest.json) to GitHub Releases.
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
for %%A in (%*) do if /i "%%~A"=="--dry-run" set "DRY_RUN=1"
set "VERSION="
for /f "tokens=2 delims== " %%V in ('findstr /c:"VERSION =" "%ROOT%\backend\version.py"') do set "VERSION=%%~V"
if not defined VERSION goto :error
if not defined DRY_RUN (
  echo [1/5] Copying package...
  mkdir "%ROOT%\updates" >nul 2>&1
  copy /y "%~dp0SupportBot-%VERSION%-win64.zip" "%ROOT%\updates\" || goto :error
  echo [2/5] Preparing manifest...
  %PYTHON% "%ROOT%\exe_build\publish_github.py" --git
  if errorlevel 1 goto :error
  copy /y "%~dp0manifest.json" "%ROOT%\updates\manifest.json" || goto :error
  pushd "%ROOT%"
  echo [3/5] Staging project changes and update files...
  git add -u
  git add -f updates\SupportBot-%VERSION%-win64.zip updates\manifest.json
  if errorlevel 1 (popd & goto :error)
  git diff --cached --quiet
  if errorlevel 1 (
    echo [4/5] Committing changes...
    git commit -m "Publish SupportBot %VERSION% update"
    if errorlevel 1 (popd & goto :error)
  ) else (
    echo [4/5] No changes to commit.
  )
  echo [5/5] Pushing to GitHub...
  git push origin HEAD:claude-ui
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
if /i not "%~1"=="--no-pause" pause
exit /b 1

:success
if /i not "%~1"=="--no-pause" pause
exit /b 0
