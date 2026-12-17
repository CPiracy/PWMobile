@echo off
cd /d "%~dp0"
uv run --script designer.py %*
if errorlevel 1 pause
