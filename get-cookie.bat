@echo off
cd /d "%~dp0"
echo Getting yamibo cookie, please wait...
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0get-cookie.ps1"
echo.
pause
