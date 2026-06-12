@echo off
setlocal EnableExtensions
title Build Consumption Pattern Analysis EXE

cd /d "%~dp0"

echo ==================================================
echo  Build EXE - Consumption Pattern Analysis
echo ==================================================
echo.

where python > nul 2> nul
if errorlevel 1 (
    echo [ERROR] Python was not found.
    echo Install Python on the developer PC first.
    goto error
)

if not exist "venv\Scripts\python.exe" (
    echo [1/5] Creating virtual environment...
    python -m venv venv
    if errorlevel 1 goto error
) else (
    echo [1/5] Using existing virtual environment.
)

echo [2/5] Activating virtual environment...
call "venv\Scripts\activate.bat"
if errorlevel 1 goto error

echo [3/5] Installing packages...
python -m pip install -r requirements-build.txt
if errorlevel 1 goto error

echo [4/5] Building executable...
python -m PyInstaller ^
    --noconfirm ^
    --onedir ^
    --name "ConsumptionPatternApp" ^
    --add-data "templates;templates" ^
    --add-data "static;static" ^
    --add-data "tesseract;tesseract" ^
    app_launcher.py
if errorlevel 1 goto error

echo [5/5] Build complete.
echo.
echo User launcher:
echo The Korean-named launcher in this project folder.
echo.
echo Packaged exe:
echo %CD%\dist\ConsumptionPatternApp\ConsumptionPatternApp.exe
echo.
pause
exit /b 0

:error
echo.
echo Build failed. Please read the error message above.
echo.
pause
exit /b 1
