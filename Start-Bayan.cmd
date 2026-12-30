@echo off
rem Double-click to start Bayan Studio. The first start installs what it needs.
cd /d "%~dp0"
where uv >nul 2>nul || (
  echo Installing uv, the Python installer Bayan Studio uses...
  winget install --id astral-sh.uv --exact --accept-package-agreements --accept-source-agreements
)
where uv >nul 2>nul || set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links"
where uv >nul 2>nul || (
  echo Please install uv from https://docs.astral.sh/uv/ and start again.
  pause
  exit /b 1
)
uv run --no-dev python -m bayan
if errorlevel 1 pause
