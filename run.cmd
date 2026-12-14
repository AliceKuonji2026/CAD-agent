@echo off
setlocal
cd /d "%~dp0"

REM One-step launcher for Windows. Double-click this file, or run:
REM   run.cmd            -> web UI
REM   run.cmd desktop    -> standalone pywebview desktop window
REM   run.cmd demo       -> offline three-turn demo
REM   run.cmd case cases\case07_flange_plate
REM   run.cmd test       -> pytest

if not exist ".venv\Scripts\python.exe" (
  echo [setup] creating .venv ...
  py -3.12 -m venv .venv 2>nul
  if not exist ".venv\Scripts\python.exe" python -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo [error] Python 3.12 not found. Install Python and retry.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install -e ".[ui,dev]"
  if errorlevel 1 (
    echo [error] dependency install failed.
    pause
    exit /b 1
  )
)

REM Make sure an existing venv has the runtime deps as well.
".venv\Scripts\python.exe" -c "import simplecadapi, pydantic" >nul 2>&1
if errorlevel 1 (
  echo [setup] installing core dependencies ...
  ".venv\Scripts\python.exe" -m pip install -e ".[ui,dev]"
)
".venv\Scripts\python.exe" -c "import fastapi, uvicorn" >nul 2>&1
if errorlevel 1 (
  echo [setup] installing UI dependencies ...
  ".venv\Scripts\python.exe" -m pip install -e ".[ui,dev]"
)

if /I "%~1"=="desktop" (
  call run_desktop.cmd
  exit /b %ERRORLEVEL%
)
if /I "%~1"=="demo" (
  ".venv\Scripts\python.exe" -m cadagent.cli demo
  pause
  exit /b 0
)
if /I "%~1"=="test" (
  ".venv\Scripts\python.exe" -m pytest -q
  pause
  exit /b 0
)
if /I "%~1"=="case" (
  if "%~2"=="" (
    echo Usage: run.cmd case cases\case07_flange_plate
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m cadagent.cli case "%~2"
  pause
  exit /b 0
)

echo [run] starting FastAPI + Three.js AI-CAD Studio (default port 7860, auto-switches if reserved)
echo [run] close this window to stop the server.
".venv\Scripts\python.exe" app.py
pause
