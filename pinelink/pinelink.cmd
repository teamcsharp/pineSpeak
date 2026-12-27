@echo off
setlocal
set "DIR=%~dp0"
where python >nul 2>&1
if %ERRORLEVEL% EQU 0 (
  python "%DIR%pinelink_cli.py" %*
  exit /b %ERRORLEVEL%
)
echo Python 3 is required to run pinelink CLI. 1>&2
exit /b 1
