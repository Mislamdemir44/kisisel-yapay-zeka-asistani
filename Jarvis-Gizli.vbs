' Siyah komut penceresi olmadan Jarvis'i baslatir
Set sh = CreateObject("WScript.Shell")
here = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
sh.Run "cmd /c """ & here & "\Jarvis.bat""", 0, False
