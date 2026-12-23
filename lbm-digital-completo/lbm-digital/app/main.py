"""Punto de entrada: inicia el servidor local (solo 127.0.0.1) y abre el navegador."""
import logging
import socket
import sys
import threading
import urllib.request
import webbrowser

from . import config, db

HOST = "127.0.0.1"
PORTS = range(5000, 5010)
log = logging.getLogger("lbm")


def _is_lbm(port):
    try:
        with urllib.request.urlopen(f"http://{HOST}:{port}/ping", timeout=1) as r:
            return r.read().decode() == "LBM digital"
    except Exception:
        return False


def _free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


def pick_port():
    """Devuelve (puerto, ya_esta_corriendo). Evita abrir dos copias sobre la misma base de datos."""
    for p in PORTS:
        if _is_lbm(p):
            return p, True
    for p in PORTS:
        if _free(p):
            return p, False
    raise RuntimeError("No hay un puerto libre para iniciar LBM digital.")


def startup_tasks():
    from .services import backup, drafts, mailer
    conn = db.open_database(config.db_path())
    try:
        drafts.cleanup(conn)
        backup.ensure_recent_backup(conn)
    except Exception:
        log.exception("Tareas de inicio fallaron (el programa sigue funcionando)")
    finally:
        conn.close()

    def retry():  # reintenta informes pendientes si hay internet; nunca bloquea el uso normal
        c = db.connect(config.db_path())
        try:
            mailer.retry_pending(c)
        except Exception:
            log.exception("Reintento de correos falló")
        finally:
            c.close()
    threading.Thread(target=retry, daemon=True).start()


def _fatal(msg):
    log.error(msg)
    try:
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "LBM digital", 0x10)
        else:
            print(msg, file=sys.stderr)
    except Exception:
        pass


def main():
    try:
        config.ensure_dirs()
        port, running = pick_port()
        url = f"http://{HOST}:{port}/"
        if running:
            webbrowser.open(url)
            return
        from waitress import serve
        from .web import create_app
        app = create_app()
        startup_tasks()
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
        serve(app, host=HOST, port=port, threads=6, ident="LBM digital")
    except Exception as e:
        logging.getLogger("lbm").exception("Error fatal al iniciar")
        _fatal(f"LBM digital no pudo iniciar.\n\n{e}\n\nRevise el registro en: {config.logs_dir()}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
