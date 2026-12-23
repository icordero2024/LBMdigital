@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto sinvenv
start "" ".venv\Scripts\pythonw.exe" run_lbm.py
exit /b 0
:sinvenv
echo Primero ejecute instalar.bat - solo hace falta una vez.
pause
exit /b 1
