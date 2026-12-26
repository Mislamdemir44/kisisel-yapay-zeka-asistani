@echo off
chcp 65001 >nul
title Jarvis
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
set PYTHONIOENCODING=utf-8
uv run --no-project --python 3.12 --with-requirements requirements.txt python app.py
if errorlevel 1 pause
