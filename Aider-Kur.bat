@echo off
chcp 65001 >nul
title Jarvis - Kod Motoru Kurulumu
echo.
echo  === JARVIS KOD MOTORU KURULUMU (ucretsiz) ===
echo.
echo [1/3] Aider kuruluyor (acik kaynak kod ajani)...
uv tool install --force --python 3.12 aider-chat
if errorlevel 1 ( echo HATA: Aider kurulamadi. & pause & exit /b 1 )
echo.
echo [2/3] Kod modeli indiriliyor (qwen2.5-coder:7b, yaklasik 4.7 GB)...
ollama pull qwen2.5-coder:7b
if errorlevel 1 ( echo HATA: Model indirilemedi. & pause & exit /b 1 )
if not exist "%~dp0ayar.json" echo {"code_model": "qwen2.5-coder:7b"}> "%~dp0ayar.json"
echo.
echo [3/3] Tamam. Jarvis'i yeniden baslatin.
echo.
pause
