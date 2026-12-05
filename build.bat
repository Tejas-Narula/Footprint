@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=.venv\Scripts\python.exe"
set "PYINSTALLER=.venv\Scripts\pyinstaller.exe"

if not exist "%PYTHON%" (
    echo [Error] Virtual environment not found at .venv\Scripts\python.exe
    exit /b 1
)

if not exist "%PYINSTALLER%" (
    echo Installing PyInstaller into .venv...
    "%PYTHON%" -m pip install pyinstaller
    if errorlevel 1 exit /b 1
)

echo Generating footprint.ico...
"%PYTHON%" -c "import main; img = main.create_tray_icon_image(False); img.save('footprint.ico', format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64)])"
if errorlevel 1 exit /b 1

echo Building dist\Footprint.exe...
"%PYINSTALLER%" --onefile --noconsole --clean --name Footprint --icon=footprint.ico ^
    --hidden-import=pynput.keyboard._win32 ^
    --hidden-import=pynput.mouse._win32 ^
    --hidden-import=pystray._win32 ^
    main.py
if errorlevel 1 exit /b 1

echo.
echo Build complete: %CD%\dist\Footprint.exe
endlocal
