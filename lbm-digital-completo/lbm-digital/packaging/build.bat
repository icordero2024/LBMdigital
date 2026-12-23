@echo off
REM Genera dist\LBM digital\LBM digital.exe (requiere haber ejecutado instalar.bat)
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m pip install pyinstaller || exit /b 1
".venv\Scripts\pyinstaller.exe" packaging\lbm.spec --noconfirm --distpath dist --workpath build || exit /b 1
echo Listo: dist\LBM digital\LBM digital.exe
echo Para crear el instalador, abra packaging\instalador.iss con Inno Setup y pulse Compilar.
