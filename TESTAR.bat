@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m unittest -v test_atrio
pause
