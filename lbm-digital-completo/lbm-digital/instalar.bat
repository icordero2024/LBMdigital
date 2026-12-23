@echo off
cd /d "%~dp0"
echo ===== Instalacion de LBM digital =====
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY goto nopython
echo Usando Python: %PY%
%PY% -m venv .venv
if errorlevel 1 goto err
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto err
echo Comprobando la instalacion...
".venv\Scripts\python.exe" -c "import flask, waitress, reportlab, keyring, tzdata; from app.main import main; print('Todo correcto')"
if errorlevel 1 goto err
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\LBM digital.lnk');$s.TargetPath='%~dp0Iniciar LBM digital.bat';$s.WorkingDirectory='%~dp0';$s.WindowStyle=7;$s.Description='LBM digital';$s.Save()"
echo.
echo Listo. Use el icono LBM digital del escritorio.
echo Si algun dia no abre, use Iniciar LBM digital - ver errores.bat
pause
exit /b 0
:nopython
echo No se encontro Python. Instale Python 3.12 desde https://www.python.org/downloads/
echo IMPORTANTE: marque la casilla Add python.exe to PATH y vuelva a ejecutar este archivo.
pause
exit /b 1
:err
echo.
echo Ocurrio un error durante la instalacion. Revise su conexion a internet y vuelva a intentar.
echo Si el error se repite, tomele una foto a esta pantalla.
pause
exit /b 1
