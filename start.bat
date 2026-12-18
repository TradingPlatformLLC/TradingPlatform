@echo off
setlocal EnableExtensions EnableDelayedExpansion
title SPY Options Desk
cd /d "%~dp0"

echo ==================================================
echo   SPY Options Desk
echo ==================================================
echo.

rem ---------- 1. Find Python ----------
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY (
    python --version >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo [ERROR] Python was not found. Install it from https://www.python.org/downloads/
    echo         and tick "Add python.exe to PATH" during setup.
    goto :fail
)

rem ---------- 2. Create the virtual environment on first run ----------
if not exist ".venv\Scripts\python.exe" (
    echo Setting up Python environment - first run only, this takes a minute...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Could not create the Python environment.
        goto :fail
    )
)
set "VPY=.venv\Scripts\python.exe"

rem ---------- 3. Install or update packages when requirements.txt changes ----------
fc /b requirements.txt ".venv\requirements.installed" >nul 2>&1
if errorlevel 1 (
    echo Installing Python packages...
    "%VPY%" -m pip install --upgrade pip >nul
    "%VPY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Package installation failed. Check your internet connection and try again.
        goto :fail
    )
    copy /y requirements.txt ".venv\requirements.installed" >nul
)

rem ---------- 4. Settings file ----------
if not exist ".env" (
    copy /y .env.example .env >nul
    echo Created .env with default settings.
)

rem ---------- 5. Is the app already running? ----------
rem If it is, and it's this version, just open it. If an older copy is still running (e.g. after
rem extracting an update), stop it so the new files are used.
set "APPVER=unknown"
if exist VERSION set /p APPVER=<VERSION
netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if errorlevel 1 goto :not_running
where curl >nul 2>&1
if errorlevel 1 goto :already_running
curl -s -m 5 http://127.0.0.1:8000/api/version > "%TEMP%\spydesk_version.txt" 2>nul
findstr /l /c:"!APPVER!" "%TEMP%\spydesk_version.txt" >nul
if not errorlevel 1 goto :already_running
curl -s -m 5 http://127.0.0.1:8000/ 2>nul | findstr /l /c:"SPY Options Desk" >nul
if errorlevel 1 (
    echo [ERROR] Another program is using port 8000. Close it and run start.bat again.
    goto :fail
)
echo An older version of the app is still running - stopping it so the update is used...
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /r /c:":8000 .*LISTENING"') do taskkill /PID %%P /F >nul 2>&1
timeout /t 3 >nul
goto :not_running
:already_running
echo The app is already running. Opening it in your browser...
start "" http://localhost:8000
timeout /t 3 >nul
exit /b 0
:not_running
echo Version !APPVER!

rem ---------- 6. Ollama ----------
where ollama >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Ollama was not found. Install it from https://ollama.com/download
    goto :fail
)
ollama list >nul 2>&1
if not errorlevel 1 goto :ollama_ready
echo Starting Ollama...
start "Ollama" /min ollama serve
set /a TRIES=0
:wait_ollama
timeout /t 2 >nul
ollama list >nul 2>&1
if not errorlevel 1 goto :ollama_ready
set /a TRIES+=1
if !TRIES! lss 15 goto :wait_ollama
echo [ERROR] Ollama did not start. Open the Ollama app from the Start menu and try again.
goto :fail
:ollama_ready

rem Read the model name from .env - default qwen3.5:9b
set "MODEL=qwen3.5:9b"
for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    if /i "%%A"=="OLLAMA_MODEL" set "MODEL=%%B"
)
ollama list | findstr /i /c:"!MODEL!" >nul
if errorlevel 1 (
    echo Downloading the AI model !MODEL! - first run only, this can take several minutes...
    ollama pull !MODEL!
    if errorlevel 1 (
        echo [ERROR] Could not download !MODEL!. Check the OLLAMA_MODEL name in .env.
        goto :fail
    )
)
echo Ollama is ready with model !MODEL!.

rem ---------- 7. Start the app and open the browser ----------
echo.
echo Starting the app at http://localhost:8000
echo Keep this window open while you use the app. Close it to stop the app.
echo.
start "" /min cmd /c "timeout /t 5 >nul && start http://localhost:8000"
"%VPY%" -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
echo.
echo The app has stopped.
pause
exit /b 0

:fail
echo.
pause
exit /b 1
