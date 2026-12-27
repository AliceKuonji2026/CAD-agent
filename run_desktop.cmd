@echo off
setlocal
cd /d "%~dp0"

REM Launch standalone desktop window (pywebview + FastAPI + Three.js Studio).
REM Pass --debug to enable WebView DevTools inside the window:
REM   run_desktop.cmd --debug

if not exist ".venv\Scripts\python.exe" (
  echo [setup] creating .venv ...
  py -3.12 -m venv .venv 2>nul
  if not exist ".venv\Scripts\python.exe" python -m venv .venv
  if not exist ".venv\Scripts\python.exe" (
    echo [error] Python 3.12 not found. Install Python and retry.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install -e ".[ui,desktop,dev]"
  if errorlevel 1 (
    echo [error] dependency install failed.
    pause
    exit /b 1
  )
)

".venv\Scripts\python.exe" -c "import simplecadapi, pydantic, fastapi, uvicorn, webview; from importlib.metadata import version; assert int(version('pywebview').split('.')[0]) >= 6" >nul 2>&1
if errorlevel 1 (
  echo [setup] installing UI + desktop dependencies ...
  ".venv\Scripts\python.exe" -m pip install -e ".[ui,desktop,dev]"
  if errorlevel 1 (
    echo [error] dependency install failed.
    pause
    exit /b 1
  )
)

if "%~1"=="" if exist ".venv\Scripts\pythonw.exe" if exist "CAD_Studio.pyw" (
  start "" ".venv\Scripts\pythonw.exe" CAD_Studio.pyw
  exit /b 0
)

echo [run] starting CAD Agent Desktop Window ...
".venv\Scripts\python.exe" desktop.py %*
if errorlevel 1 pause
