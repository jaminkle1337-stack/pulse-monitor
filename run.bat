@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "app.py" (
    echo [PULSE] app.py was not found next to run.bat.
    pause
    exit /b 1
)

set "PY="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"

if not defined PY (
    py -3 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PY=py -3"
)

if not defined PY (
    echo [PULSE] Python 3.10+ was not found.
    echo Install it from https://www.python.org/downloads/ and enable "Add python.exe to PATH".
    pause
    exit /b 1
)

%PY% -c "import psutil" >nul 2>&1
if errorlevel 1 (
    echo [PULSE] Installing dependencies from requirements.txt...
    %PY% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [PULSE] Could not install the dependencies.
        pause
        exit /b 1
    )
)

echo [PULSE] Starting at http://127.0.0.1:8787
echo [PULSE] The browser will open automatically. Press Ctrl+C to stop.
%PY% app.py

if errorlevel 1 (
    echo [PULSE] The server stopped with an error.
    pause
)

exit /b 0
