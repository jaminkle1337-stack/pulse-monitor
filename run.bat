@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "data" mkdir "data" >nul 2>&1
set "LOG=%~dp0data\run.log"
echo.>>"%LOG%"
echo [%date% %time%] run.bat started>>"%LOG%"

if not exist "app.py" (
    echo [PULSE] app.py was not found next to run.bat.
    pause
    exit /b 1
)

set "APP_ARGS="
if /i "%~1"=="--no-browser" set "APP_ARGS=--no-browser"

rem If the server is already running, only open a new tab.
where curl.exe >nul 2>&1
if not errorlevel 1 (
    curl.exe --noproxy "*" --max-time 1 -s http://127.0.0.1:8787/api/health 2>nul | findstr /i /c:"ok" >nul
    if not errorlevel 1 (
        echo [PULSE] Already running at http://127.0.0.1:8787
        echo [%date% %time%] already running>>"%LOG%"
        if /i not "%~1"=="--no-browser" start "" http://127.0.0.1:8787
        exit /b 0
    )
)

set "PY="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=python"

if not defined PY (
    py -3 -c "import sys" >nul 2>&1
    if not errorlevel 1 set "PY=py -3"
)

rem Last-resort fallback for environments that ship a portable Python.
if not defined PY (
    if exist "%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" (
        set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
    )
)

if not defined PY (
    echo [PULSE] Python 3.10+ was not found.
    echo Install it from https://www.python.org/downloads/ and enable "Add python.exe to PATH".
    echo [%date% %time%] python not found>>"%LOG%"
    pause
    exit /b 1
)

echo [%date% %time%] python: %PY%>>"%LOG%"

rem The bundled vendor/psutil (if present) is loaded by app.py itself.
if not exist "vendor\psutil\__init__.py" (
    %PY% -c "import psutil" >nul 2>&1
    if errorlevel 1 (
        echo [PULSE] Installing dependencies from requirements.txt...
        echo [%date% %time%] installing requirements>>"%LOG%"
        %PY% -m pip install -r requirements.txt >>"%LOG%" 2>&1
        if errorlevel 1 (
            echo [PULSE] Could not install the dependencies. See data\run.log.
            pause
            exit /b 1
        )
    )
)

echo [PULSE] Starting at http://127.0.0.1:8787
echo [PULSE] The browser will open automatically. Log: data\run.log
echo [%date% %time%] starting app.py>>"%LOG%"
%PY% app.py %APP_ARGS% >>"%LOG%" 2>&1
set "CODE=%ERRORLEVEL%"
echo [%date% %time%] app.py exited with %CODE%>>"%LOG%"

if not "%CODE%"=="0" (
    echo [PULSE] The server stopped with an error. Last log lines:
    powershell -NoProfile -Command "Get-Content -LiteralPath '%LOG%' -Tail 25"
    pause
)

exit /b 0
