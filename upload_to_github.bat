@echo off
title Upload ResolveX to GitHub
color 0A
echo ===================================================
echo           RESOLVEX GITHUB UPLOAD SCRIPT
echo ===================================================
echo.
cd /d "C:\Users\prakh\OneDrive\Desktop\ResolveX"

set GIT="C:\Users\prakh\AppData\Local\GitHubDesktop\app-3.5.12\resources\app\git\cmd\git.exe"

echo 1. Checking git status...
%GIT% status
echo.

echo 2. Pushing to branch 'main' at https://github.com/Prakhar2404/ResolveX.git ...
echo (If a GitHub sign-in window opens in your browser, please click 'Authorize')
echo.
%GIT% push -u origin main

echo.
if %ERRORLEVEL% EQU 0 (
    color 0A
    echo ===================================================
    echo      SUCCESS! Project uploaded to GitHub!
    echo   Visit: https://github.com/Prakhar2404/ResolveX
    echo ===================================================
) else (
    color 0C
    echo ===================================================
    echo      Push encountered an issue or was cancelled.
    echo ===================================================
)

echo.
pause
