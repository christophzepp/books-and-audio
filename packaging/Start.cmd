@echo off
setlocal
powershell.exe -NoProfile -File "%~dp0portable.ps1" start
if errorlevel 1 goto failed
choice /C JN /M "Einmaligen Einrichtungscode in diesem Fenster anzeigen"
if errorlevel 2 exit /b 0
powershell.exe -NoProfile -File "%~dp0portable.ps1" setup-code
pause
exit /b
:failed
echo Start fehlgeschlagen. Docker Desktop, Linux-Container und PowerShell-Freigabe pruefen.
pause
exit /b 1
