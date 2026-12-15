@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

:: Optional version: build_exe.bat 1.2.3
set "VERSION=%~1"
if "%VERSION%"=="" (
    set "APP_NAME=KinoLog"
) else (
    set "APP_NAME=KinoLog_v%VERSION%"
)

echo ========================================
echo    KinoLog EXE build
echo ========================================
echo.

:: ---- find Python ----
set "PYTHON_EXE="
if defined PYTHON (
    "%PYTHON%" --version >nul 2>&1
    if !ERRORLEVEL! EQU 0 (
        set PYTHON_EXE="%PYTHON%"
    ) else (
        echo [ERROR] PYTHON is set but does not work: %PYTHON%
        exit /b 1
    )
)
if not defined PYTHON_EXE (
    py -3 --version >nul 2>&1
    if !ERRORLEVEL! EQU 0 set PYTHON_EXE=py -3
)
if not defined PYTHON_EXE (
    py --version >nul 2>&1
    if !ERRORLEVEL! EQU 0 set PYTHON_EXE=py
)
if not defined PYTHON_EXE (
    python --version >nul 2>&1
    if !ERRORLEVEL! EQU 0 set PYTHON_EXE=python
)
if not defined PYTHON_EXE (
    echo [ERROR] Python not found.
    echo.
    echo Install Python 3.10+ and make sure it is on PATH,
    echo or run with PYTHON set, for example:
    echo   set PYTHON=C:\Python312\python.exe
    echo   build_exe.bat
    echo.
    echo If you see the Microsoft Store stub, disable it in:
    echo   Settings ^> Apps ^> Advanced app settings ^> App execution aliases
    exit /b 1
)

echo Using Python:
%PYTHON_EXE% --version
echo.

echo [1/3] Generating icon...
%PYTHON_EXE% generate_icon.py
if %ERRORLEVEL% NEQ 0 (
    echo [WARN] Icon generation failed, continuing...
)

echo.
echo [2/3] Building %APP_NAME%.exe ...
%PYTHON_EXE% -m PyInstaller ^
    --noconfirm ^
    --onefile ^
    --windowed ^
    --name "%APP_NAME%" ^
    --icon=kino.ico ^
    --add-data "templates;templates" ^
    --add-data "static;static" ^
    --hidden-import uvicorn ^
    --hidden-import uvicorn.logging ^
    --hidden-import uvicorn.loops ^
    --hidden-import uvicorn.loops.auto ^
    --hidden-import uvicorn.protocols ^
    --hidden-import uvicorn.protocols.http ^
    --hidden-import uvicorn.protocols.http.auto ^
    --hidden-import uvicorn.protocols.websockets ^
    --hidden-import uvicorn.protocols.websockets.auto ^
    --hidden-import uvicorn.lifespan ^
    --hidden-import uvicorn.lifespan.on ^
    --hidden-import pystray._win32 ^
    --hidden-import aiosqlite ^
    --hidden-import PIL ^
    --hidden-import httpx ^
    --hidden-import httpcore ^
    --hidden-import app ^
    --hidden-import database ^
    --hidden-import tmdb ^
    --hidden-import kinopoisk ^
    --hidden-import kinorium ^
    --hidden-import hlc ^
    --hidden-import backup ^
    --hidden-import dropbox_auth ^
    --hidden-import images ^
    --hidden-import sync ^
    --hidden-import sync_backends ^
    --hidden-import sync_config ^
    --hidden-import timezone_utils ^
    main.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Build FAILED
    exit /b 1
)

echo.
echo [3/3] Done.
if exist "config\.env" (
    echo NOTE: config\.env exists. For a portable build place it next to exe as config\.env
)

echo.
echo ========================================
echo    BUILD OK: dist\%APP_NAME%.exe
echo ========================================
echo.
echo Run dist\%APP_NAME%.exe
pause
