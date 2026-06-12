@echo off
setlocal EnableExtensions
title Consumption Pattern Analysis

cd /d "%~dp0"

echo ==================================================
echo  Consumption Pattern Analysis Web App
echo ==================================================
echo.
echo This is the file users should double-click.
echo.

set "APP_EXE=%CD%\dist\ConsumptionPatternApp\ConsumptionPatternApp.exe"
set "DEV_PY=%CD%\venv\Scripts\python.exe"

if exist "%DEV_PY%" (
    echo Starting local source app:
    echo %DEV_PY% app.py
    echo.
    start "" /min cmd /c "timeout /t 3 /nobreak > nul & rundll32 url.dll,FileProtocolHandler http://127.0.0.1:5000"
    "%DEV_PY%" app.py
    set EXIT_CODE=%ERRORLEVEL%
    echo.
    echo App stopped. Exit code: %EXIT_CODE%
    pause
    exit /b %EXIT_CODE%
)

if exist "%APP_EXE%" (
    echo Starting packaged app:
    echo %APP_EXE%
    echo.
    "%APP_EXE%"
    set EXIT_CODE=%ERRORLEVEL%
    echo.
    echo App stopped. Exit code: %EXIT_CODE%
    pause
    exit /b %EXIT_CODE%
)

echo [ERROR] Packaged app was not found.
echo.
echo Expected file:
echo %APP_EXE%
echo.
echo This launcher is designed for users without Python.
echo Please build the exe first by running build_exe.bat on a developer PC.
echo.

echo No packaged exe and no developer Python environment were found.
echo The app cannot start on this PC yet.
echo.
pause
exit /b 1
