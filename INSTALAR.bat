@echo off
cd /d "%~dp0"
py -3 -m venv .venv
if errorlevel 1 goto erro
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto erro
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\Atrio Cafe 2.0.lnk');$s.TargetPath=(Join-Path (Get-Location) 'INICIAR.bat');$s.WorkingDirectory=(Get-Location).Path;$s.Save()"
echo Instalacao concluida. Use INICIAR.bat ou o atalho na area de trabalho.
pause
exit /b 0
:erro
echo Falha na instalacao. Verifique Python e internet.
pause
exit /b 1
