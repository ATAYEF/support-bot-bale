@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem Publish the built SupportBot package (ZIP + signed manifest.json) to GitHub Releases.
rem Token: GITHUB_TOKEN (or GH_TOKEN) environment variable, asked interactively if missing.
rem Optional: GITHUB_REPO, SUPPORTBOT_RELEASE_TAG, SUPPORTBOT_RELEASE_NOTES, SUPPORTBOT_UPDATE_PRIVATE_KEY.
rem Dry run (no upload): github_publish.bat --dry-run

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

if not defined GITHUB_TOKEN if defined GH_TOKEN set "GITHUB_TOKEN=%GH_TOKEN%"
set "DRY_RUN="
for %%A in (%*) do if /i "%%~A"=="--dry-run" set "DRY_RUN=1"
if not defined DRY_RUN if not defined GITHUB_TOKEN (
  set /p "GITHUB_TOKEN=GitHub token (repo scope): "
)
if not defined DRY_RUN if not defined GITHUB_TOKEN (
  echo [ERROR] GITHUB_TOKEN is required.
  goto :error
)

%PYTHON% "%ROOT%\exe_build\publish_github.py" %*
if errorlevel 1 goto :error

echo.
echo [OK] GitHub publish finished.
goto :done

:error
echo.
echo [ERROR] GitHub publish failed.
:done
if /i not "%~1"=="--no-pause" pause
exit /b 0
