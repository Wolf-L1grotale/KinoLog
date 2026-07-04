@echo off
setlocal enabledelayedexpansion

echo ========================================
echo    KinoLog Builder (Windows + Android)
echo ========================================
echo.

:: ==================== WINDOWS ====================
echo [WINDOWS] Generating icon...
python generate_icon.py

echo [WINDOWS] Building exe...
python -m PyInstaller ^
    --noconfirm ^
    --onefile ^
    --windowed ^
    --name KinoLog ^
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
    main.py

if exist .env (
    echo [WINDOWS] Bundling .env...
    copy .env dist\KinoLog.exe.env >nul 2>&1
)

if %ERRORLEVEL% EQU 0 (
    echo [WINDOWS] Build OK: dist\KinoLog.exe
) else (
    echo [WINDOWS] Build FAILED
)
echo.

:: ==================== ANDROID ====================
if not defined ANDROID_HOME (
    set "ANDROID_HOME=C:\Users\Admin\AppData\Local\Android\Sdk"
)

if not defined JAVA_HOME (
    set "JAVA_HOME=C:\Program Files\Java\jdk-21"
)

if not defined ANDROID_HOME (
    echo [ANDROID] ANDROID_HOME not set, skipping Android build.
    echo   Install Android Studio and set ANDROID_HOME to build APK.
    goto :done
)

if not exist "%ANDROID_HOME%" (
    echo [ANDROID] SDK not found at %ANDROID_HOME%, skipping.
    goto :done
)

echo [ANDROID] Using SDK: %ANDROID_HOME%
echo.

echo [ANDROID] Copying Python files...
if not exist "android\app\src\main\python" mkdir "android\app\src\main\python"
if not exist "android\app\src\main\assets\templates" mkdir "android\app\src\main\assets\templates"
if not exist "android\app\src\main\assets\static" mkdir "android\app\src\main\assets\static"

copy /Y "app.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "database.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "tmdb.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "kinopoisk.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "kinorium.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "backup.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "dropbox_auth.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "images.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "sync.py" "android\app\src\main\python\" >nul 2>&1
copy /Y "timezone_utils.py" "android\app\src\main\python\" >nul 2>&1
echo [ANDROID] Python files copied

echo [ANDROID] Copying templates...
xcopy /E /I /Y /Q "templates\*" "android\app\src\main\assets\templates\" >nul 2>&1

echo [ANDROID] Copying static files...
xcopy /E /I /Y /Q "static\*" "android\app\src\main\assets\static\" >nul 2>&1

if exist ".env" (
    copy /Y ".env" "android\app\src\main\assets\" >nul 2>&1
    echo [ANDROID] .env copied
)

echo [ANDROID] Generating icons...
python -c "from PIL import Image, ImageDraw; sizes = {'mipmap-hdpi': 72, 'mipmap-xhdpi': 96, 'mipmap-xxhdpi': 144}; [Image.new('RGBA', (s, s), (30, 30, 30, 255)).save(f'android/app/src/main/res/{folder}/ic_launcher.png') for folder, s in sizes.items()]"
echo [ANDROID] Icons generated

echo [ANDROID] Building APK...
echo.

pushd android
call gradlew.bat assembleDebug
popd

if %ERRORLEVEL% EQU 0 (
    echo.
    echo [ANDROID] Build OK: android\app\build\outputs\apk\debug\app-debug.apk
) else (
    echo.
    echo [ANDROID] Build FAILED
)

:done
echo.
echo ========================================
echo    BUILD COMPLETE
echo ========================================
echo   Windows: dist\KinoLog.exe
echo   Android: android\app\build\outputs\apk\debug\app-debug.apk
echo.
