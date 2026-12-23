import os
import threading
import time

from flask import flash, jsonify, redirect, render_template, request, send_file

from . import bp
from .. import config
from ..errors import ValidationError
from ..services import backup, mailer, security
from ..web import check_pin, get_conn
from .home import form


@bp.get("/ping")
def ping():
    return "LBM digital"


@bp.post("/apagar")
def apagar():
    threading.Thread(target=lambda: (time.sleep(1.0), os._exit(0)), daemon=True).start()
    return render_template("error.html", message="LBM digital se cerró. Ya puede cerrar esta ventana. "
                                                 "Para volver a usarlo, abra el ícono «LBM digital».", ok=True)


# ---------------- respaldos ----------------
@bp.get("/respaldos")
def respaldos():
    conn = get_conn()
    return render_template("respaldos.html", rows=backup.list_backups(conn), drives=backup.list_removable_drives(),
                           last_usb=backup.last_usb_copy(conn), tab="respaldos", folder=str(config.backups_dir()))


@bp.post("/respaldos/crear")
def respaldo_crear():
    b = backup.create_backup(get_conn(), "manual")
    flash(f"Respaldo creado y verificado: {b['filename']}", "ok")
    return redirect("/respaldos")


@bp.get("/respaldos/<int:bid>/descargar")
def respaldo_descargar(bid):
    b = backup.get_backup(get_conn(), bid)
    if not b["exists"]:
        raise ValidationError("El archivo de ese respaldo ya no está en la computadora.")
    return send_file(b["path"], as_attachment=True, download_name=b["filename"])


@bp.post("/respaldos/usb")
def respaldo_usb():
    conn = get_conn()
    ids = [int(x) for x in request.form.getlist("ids")] or backup.recent_ids(conn, 5)
    folder = form("folder_custom") or form("drive")
    n = backup.copy_to_folder(conn, ids, folder)
    flash(f"Copia verificada correctamente: {n} respaldo(s) copiado(s) a {folder}.", "ok")
    return redirect("/respaldos")


@bp.post("/respaldos/restaurar")
def respaldo_restaurar():
    check_pin()
    f = request.files.get("file")
    if not f or not f.filename:
        raise ValidationError("Elija el archivo de respaldo (.lbmbackup).")
    if form("understand") != "1":
        raise ValidationError("Marque la casilla para confirmar que entiende que se reemplazarán los datos actuales.")
    config.ensure_dirs()
    tmp = config.tmp_dir() / "subido.lbmbackup"
    f.save(tmp)
    try:
        res = backup.restore_backup(get_conn(), tmp)
    finally:
        tmp.unlink(missing_ok=True)
    flash(f"Datos restaurados. Antes se guardó una copia de seguridad de lo anterior ({res['safety']}).", "ok")
    return redirect("/")


# ---------------- ajustes (PIN y correo) ----------------
@bp.get("/ajustes")
def ajustes():
    conn = get_conn()
    return render_template("ajustes.html", sec=security.get_status(conn), mail=mailer.get_config(conn), tab="ajustes")


@bp.post("/ajustes/pin/crear")
def pin_crear():
    if form("pin") != form("pin2"):
        raise ValidationError("Los dos PIN no coinciden. Escríbalos de nuevo.")
    security.set_initial_pin(get_conn(), form("pin"))
    flash("PIN creado. Guárdelo en un lugar seguro.", "ok")
    return redirect("/ajustes")


@bp.post("/ajustes/pin/cambiar")
def pin_cambiar():
    if form("new1") != form("new2"):
        raise ValidationError("Los dos PIN nuevos no coinciden.")
    security.change_pin(get_conn(), form("current"), form("new1"))
    flash("PIN cambiado.", "ok")
    return redirect("/ajustes")


@bp.post("/ajustes/correo")
def correo_guardar():
    check_pin()
    mailer.save_config(get_conn(), host=form("host"), port=form("port"), user=form("user"),
                       recipient=form("recipient"), password=request.form.get("password") or None)
    flash("Configuración de correo guardada.", "ok")
    return redirect("/ajustes")


@bp.post("/ajustes/correo/probar")
def correo_probar():
    try:
        mailer.send_test(get_conn())
        flash("Correo de prueba enviado. Revise la bandeja del destinatario.", "ok")
    except Exception as e:
        flash(getattr(e, "message", str(e)), "error")
    return redirect("/ajustes")
