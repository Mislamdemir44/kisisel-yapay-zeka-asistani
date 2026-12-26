@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
set PYTHONIOENCODING=utf-8
uv run --no-project --python 3.12 --with-requirements requirements.txt python app.py --selftest
pause
