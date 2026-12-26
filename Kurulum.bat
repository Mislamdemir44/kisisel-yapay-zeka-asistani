@echo off
chcp 65001 >nul
title Jarvis Kurulum
set "HERE=%~dp0"
echo.
echo  === JARVIS KURULUM ===
echo.
echo [1/3] Masaustu kisayolu olusturuluyor...
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Jarvis.lnk'); $s.TargetPath='wscript.exe'; $s.Arguments='\"%HERE%Jarvis-Gizli.vbs\"'; $s.WorkingDirectory='%HERE%'; $s.IconLocation='%HERE%jarvis.ico'; $s.Description='Jarvis Komut Merkezi'; $s.Save()"
echo      Tamam: Masaustunde "Jarvis" simgesi var.
echo.
set /p OTO=[2/3] Windows acilinca Jarvis otomatik baslasin mi? (E/H): 
if /i "%OTO%"=="E" (
  powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Jarvis.lnk'); $s.TargetPath='wscript.exe'; $s.Arguments='\"%HERE%Jarvis-Gizli.vbs\"'; $s.WorkingDirectory='%HERE%'; $s.IconLocation='%HERE%jarvis.ico'; $s.Save()"
  echo      Otomatik baslatma acildi.
)
echo.
set /p KOD=[3/3] Kod yazma icin daha guclu ucretsiz model indirilsin mi (yaklasik 4.7 GB)? (E/H): 
if /i "%KOD%"=="E" (
  ollama pull qwen2.5-coder:7b
  if not exist "%HERE%ayar.json" echo {"code_model": "qwen2.5-coder:7b"}> "%HERE%ayar.json"
  echo      Kod modeli ayarlandi.
)
echo.
echo  Kurulum bitti. Masaustundeki Jarvis simgesine cift tiklayin.
pause
