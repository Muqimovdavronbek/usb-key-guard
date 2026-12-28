@echo off
chcp 65001 >nul
setlocal
set "PROJECT_DIR=%~dp0"
set "PROJECT_DIR=%PROJECT_DIR:~0,-1%"

echo === USB Key Guard — Windows o'rnatish ===
echo Loyiha manzili: %PROJECT_DIR%

where python >nul 2>nul
if errorlevel 1 (
    echo [XATO] Python topilmadi! https://www.python.org/downloads/ dan Python o'rnating.
    pause
    exit /b 1
)

echo Kutubxonalar o'rnatilmoqda (requests, opencv-python)...
python -m pip install --upgrade requests opencv-python

if not exist "%PROJECT_DIR%\.env" (
    echo.
    echo Sozlash ustasi ishga tushirilmoqda...
    python "%PROJECT_DIR%\Fleshka.py" --setup
)

echo.
set /p AUTOSTART="Kompyuter yonganda avtomatik fon rejimida ishga tushsinmi? [Y/n]: "
if /i "%AUTOSTART%"=="" set "AUTOSTART=Y"
if /i "%AUTOSTART%"=="Y" (
    set "STARTUP_VBS=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\USBKeyGuard.vbs"
    (
        echo Set WshShell = CreateObject("WScript.Shell"^)
        echo WshShell.CurrentDirectory = "%PROJECT_DIR%"
        echo WshShell.Run "pythonw.exe ""%PROJECT_DIR%\Fleshka.py""", 0, False
    ) > "%STARTUP_VBS%"
    echo [OK] Avtomatik ishga tushish qo'shildi: %STARTUP_VBS%
)

echo.
echo Tayyor! Hozir ishga tushirish uchun: python "%PROJECT_DIR%\Fleshka.py"
pause
