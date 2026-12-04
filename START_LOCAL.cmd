@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "FOLIO_PY=python"
if exist ".venv\Scripts\python.exe" set "FOLIO_PY=.venv\Scripts\python.exe"
"%FOLIO_PY%" -c "import fastapi, uvicorn, requests, bs4, lxml, tzdata, openpyxl, xlrd, playwright, exchange_calendars, pypdf; from langgraph.graph import StateGraph; from langgraph.checkpoint.sqlite import SqliteSaver" >nul 2>&1
if errorlevel 1 (
    if not exist ".venv\Scripts\python.exe" (
        python -m venv .venv
        if errorlevel 1 goto failed
    )
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
    set "FOLIO_PY=.venv\Scripts\python.exe"
)
"%FOLIO_PY%" start.py %*
if errorlevel 1 goto failed
exit /b 0
:failed
echo DRAKOS could not start. Check Python 3.11+ and the message above.
pause
exit /b 1
