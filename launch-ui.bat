@echo off
setlocal
cd /d "%~dp0"
set "REPORT_SANDBOX=%~1"
if not defined REPORT_SANDBOX set "REPORT_SANDBOX=%~dp0analyst-sandbox"
uv run --no-project --python 3.12 python tools/launch_ui.py --workspace "%REPORT_SANDBOX%"
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" pause
exit /b %RESULT%
