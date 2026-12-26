@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
set "SES=%USERPROFILE%\.openjarvis\piper-voices"
if not exist "%SES%" mkdir "%SES%"
uv run --no-project --python 3.12 --with piper-tts python -m piper.download_voices tr_TR-dfki-medium --data-dir "%SES%"
pause
