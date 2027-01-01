@echo off
setlocal
cd /d "%~dp0"
python -m water %*
if errorlevel 1 (
  echo.
  echo Water exited with an error.
  pause
)
