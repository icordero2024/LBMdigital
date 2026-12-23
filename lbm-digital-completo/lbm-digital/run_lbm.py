import os
import sys
import traceback


def _report(detail):
    """Si algo falla antes de que el programa arranque (por ejemplo, falta una dependencia),
    lo anota y lo muestra: con pythonw no hay consola y el error pasaría en silencio."""
    base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "LBM digital", "logs")
    log = os.path.join(base, "arranque.log")
    try:
        os.makedirs(base, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(detail + "\n")
    except Exception:
        pass
    msg = ("LBM digital no pudo iniciar.\n\n" + detail.strip().splitlines()[-1] +
           "\n\nSi falta algun componente, ejecute de nuevo instalar.bat.\nDetalle guardado en:\n" + log)
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "LBM digital", 0x10)
        else:
            print(msg, file=sys.stderr)
    except Exception:
        pass


try:
    from app.main import main
except Exception:
    _report(traceback.format_exc())
    raise SystemExit(1)

if __name__ == "__main__":
    main()
