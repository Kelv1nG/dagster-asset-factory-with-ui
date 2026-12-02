@echo off
setlocal
cd /d "%~dp0"
set "REPORT_SANDBOX=%~1"
if not defined REPORT_SANDBOX set "REPORT_SANDBOX=%~dp0analyst-sandbox"
uv run python -m report_workbench.ui --workspace "%REPORT_SANDBOX%"
if errorlevel 1 pause
