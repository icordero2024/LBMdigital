# LBM digital — Instalación, respaldos y mantenimiento

## Requisitos
Windows 10/11 con **Python 3.12** (solo para la instalación sencilla) — o el instalador `.exe` si se compila (ver abajo).

## Instalación sencilla (con Python)
1. Instale Python 3.12 desde <https://www.python.org/downloads/> y marque **«Add python.exe to PATH»**.
2. Copie la carpeta `lbm-digital` al equipo (por ejemplo `C:\LBM digital\`).
3. Haga doble clic en **`instalar.bat`** (necesita internet **solo esta vez**). Crea el ícono «LBM digital» en el escritorio.
4. Use el ícono del escritorio para abrir el programa.

## Crear un instalador `.exe` (opcional, para otra computadora sin Python)
1. Tras `instalar.bat`, ejecute `packaging\build.bat` → genera `dist\LBM digital\LBM digital.exe`.
2. Para un instalador único, abra `packaging\instalador.iss` con **Inno Setup** y pulse Compilar.
> Este paso de empaquetado depende de PyInstaller/Inno Setup en Windows; pruébelo en la computadora destino
> antes de depender de él.

## Dónde se guardan las cosas
| Qué | Dónde |
|---|---|
| Base de datos en uso | `%LOCALAPPDATA%\LBM digital\lbm.db` (fuera de OneDrive a propósito) |
| Respaldos | `Documentos\LBM digital\Respaldos\` |
| Informes PDF/CSV | `Documentos\LBM digital\Informes\` |
| Registro de errores | `%LOCALAPPDATA%\LBM digital\logs\lbm.log` |

> No copie ni sincronice `lbm.db` con OneDrive/Drive mientras el programa está en uso. Use los **respaldos**.

## Respaldos
- **Automáticos:** al cerrar caja y al iniciar si el último tiene más de 24 horas. Se conservan los 30 más recientes
  más uno por mes de los últimos 12 meses.
- **Manual:** *Informes y respaldos → Respaldos → Crear respaldo ahora*.
- **A memoria USB:** en la misma pantalla, **Copiar a USB** (elija la unidad). Se verifica la copia. El inicio avisa
  si pasan más de 7 días sin copiar a USB. **Hágalo con frecuencia: si el disco falla, los respaldos del mismo disco se pierden.**
- Los respaldos **no incluyen el PIN ni la contraseña/usuario del correo**.

## Restaurar (por ejemplo, en otra computadora)
1. Instale LBM digital en la computadora nueva y ábralo.
2. Cree el PIN (Ajustes).
3. *Respaldos → Restaurar datos*: elija el archivo `.lbmbackup` (de la USB), marque la casilla y escriba el PIN.
4. El sistema valida el archivo, guarda una copia de lo que había y recién entonces reemplaza los datos.
   Si el archivo está dañado, **no toca nada**.
5. Configure de nuevo el correo (Ajustes), porque no viaja en el respaldo.

## Restablecer el PIN (requiere estar frente a la computadora)
Abra una ventana de comandos en la carpeta del programa y ejecute:
```
.venv\Scripts\python.exe -m tools.reset_pin
```
Escriba `RESTABLECER` cuando se lo pida. Luego abra el programa y cree un PIN nuevo. Queda en el registro de auditoría.
El PIN protege contra empleados curiosos; no protege contra alguien con acceso total a la computadora.

## Actualizar el programa
Reemplace los archivos de la carpeta (menos `.venv`) y vuelva a abrir. La base de datos se actualiza sola.
Haga un respaldo antes.

## Para quien da soporte
- Ejecutar pruebas: `pip install -r requirements-dev.txt` y `python -m pytest`.
- Solo escucha en `127.0.0.1` (no accesible desde la red). Puertos 5000–5009.

## Si el programa no se abre
1. Use **`Iniciar LBM digital - ver errores.bat`** (misma carpeta). Abre una ventana negra que **muestra el error**.
   Tómele una foto o copie el texto.
2. Si dice que primero ejecute `instalar.bat`, hágalo (necesita internet) y lea el resultado: debe terminar con
   «Todo correcto». Si falla, es casi siempre por Python mal instalado (falta marcar «Add python.exe to PATH»)
   o por falta de internet.
3. Si el navegador no se abre solo, escriba en la barra de direcciones: `http://127.0.0.1:5000`
4. Revise los registros en `%LOCALAPPDATA%\LBM digital\logs\` (`arranque.log` y `lbm.log`).
5. Si el ícono del escritorio no existe, haga doble clic directamente en `Iniciar LBM digital.bat`.
