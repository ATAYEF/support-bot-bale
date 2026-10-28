@echo off
rem Registers run.bat as a Scheduled Task that starts at boot (before login) and runs hidden.
rem Run this file once from an elevated (Administrator) Command Prompt.
setlocal
set "BOT_DIR=%~dp0.."
schtasks /Create /TN "SupportBot" /TR "cmd /c \"%BOT_DIR%\run.bat\"" /SC ONSTART /RU SYSTEM /RL HIGHEST /F
if errorlevel 1 (echo Failed to create the task. Run as Administrator.) else (echo Task created. Start it now with: schtasks /Run /TN SupportBot)
