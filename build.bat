@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo [GeminiQuotaHUD] Preparing build...

if not exist "assets\app.ico" (
    echo [GeminiQuotaHUD] assets\app.ico not found, generating icon...
    python "scripts\generate_icon.py"
    if errorlevel 1 (
        echo [ERROR] Failed to generate assets\app.ico
        exit /b 1
    )
)

if exist "dist\GeminiQuotaHUD.exe" del /f /q "dist\GeminiQuotaHUD.exe"
if exist "dist\GeminiQuotaHUD_win64.zip" del /f /q "dist\GeminiQuotaHUD_win64.zip"

python -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --onedir ^
    --windowed ^
    --name GeminiQuotaHUD ^
    --icon assets/app.ico ^
    --exclude-module tkinter ^
    --exclude-module matplotlib ^
    --exclude-module numpy ^
    --exclude-module pandas ^
    --exclude-module scipy ^
    --exclude-module pytest ^
    --exclude-module unittest ^
    main.py

if errorlevel 1 (
    echo [ERROR] PyInstaller build failed!
    exit /b 1
)

echo [GeminiQuotaHUD] Compressing release archive...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path 'dist\GeminiQuotaHUD' -DestinationPath 'dist\GeminiQuotaHUD_win64.zip' -Force"

if errorlevel 1 (
    echo [ERROR] Failed to create dist\GeminiQuotaHUD_win64.zip!
    exit /b 1
)

echo [GeminiQuotaHUD] Build succeeded: dist\GeminiQuotaHUD\GeminiQuotaHUD.exe
echo [GeminiQuotaHUD] Release archive created: dist\GeminiQuotaHUD_win64.zip
endlocal
