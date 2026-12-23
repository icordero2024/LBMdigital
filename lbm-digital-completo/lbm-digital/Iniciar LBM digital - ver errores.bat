@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" goto sinvenv
echo Iniciando LBM digital. No cierre esta ventana mientras use el programa.
echo.
".venv\Scripts\python.exe" run_lbm.py
echo.
echo El programa se detuvo. Si arriba aparece un error, tomele una foto o copielo.
pause
exit /b 0
:sinvenv
echo Primero ejecute instalar.bat - solo hace falta una vez.
pause
exit /b 1
