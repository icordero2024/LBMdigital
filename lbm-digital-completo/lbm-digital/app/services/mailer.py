"""Envío del informe por correo (SMTP). La contraseña vive en el almacén seguro del sistema (keyring),
nunca en el código, la base de datos ni los respaldos."""
import re
import smtplib
import socket
import ssl
from email.message import EmailMessage
from pathlib import Path

from .. import clock, config
from ..db import transaction
from ..errors import LBMError, ValidationError
from . import audit, money, reports, settings

SERVICE = "LBM digital"
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
NO_NET = ("No hay conexión a internet o no se pudo contactar al servidor de correo. "
          "El informe quedó guardado y se podrá enviar después.")


def _keyring():
    try:
        import keyring
        return keyring
    except Exception:
        raise LBMError("No se pudo acceder al almacén seguro de contraseñas del sistema.")


def get_config(conn):
    user = settings.get(conn, "smtp_user", "") or ""
    has_pw = False
    if user:
        try:
            has_pw = bool(_keyring().get_password(SERVICE, user))
        except Exception:
            has_pw = False
    cfg = {"host": settings.get(conn, "smtp_host", "smtp.gmail.com"), "port": settings.get_int(conn, "smtp_port", 587),
           "user": user, "recipient": settings.get(conn, "report_recipient", "") or "", "has_password": has_pw}
    cfg["configured"] = bool(cfg["host"] and cfg["user"] and cfg["recipient"] and has_pw)
    return cfg


def save_config(conn, *, host, port, user, recipient, password=None):
    """El PIN se verifica antes de llamar."""
    host, user, recipient = host.strip(), user.strip(), recipient.strip()
    if not host:
        raise ValidationError("Escriba el servidor de correo (para Gmail: smtp.gmail.com).")
    try:
        port = int(port)
    except (TypeError, ValueError):
        raise ValidationError("El puerto debe ser un número (para Gmail: 587).")
    if not _EMAIL.match(user) or not _EMAIL.match(recipient):
        raise ValidationError("Revise las direcciones de correo: parecen incompletas.")
    if password:
        try:
            _keyring().set_password(SERVICE, user, password.replace(" ", ""))
        except LBMError:
            raise
        except Exception:
            raise LBMError("No se pudo guardar la contraseña en el almacén seguro del sistema.")
    with transaction(conn):
        settings.set_value(conn, "smtp_host", host)
        settings.set_value(conn, "smtp_port", port)
        settings.set_value(conn, "smtp_user", user)
        settings.set_value(conn, "report_recipient", recipient)
        audit.log(conn, "correo_configurado", "settings", None, {"servidor": host, "puerto": port, "destino": recipient})


def _smtp_send(cfg, password, msg):
    try:
        if cfg["port"] == 465:
            server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=25, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=25)
        with server:
            if cfg["port"] != 465:
                server.starttls(context=ssl.create_default_context())
            server.login(cfg["user"], password)
            server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise LBMError("El correo rechazó el usuario o la contraseña. Con Gmail debe usar una «contraseña de "
                       "aplicación» (ver la guía de correo).", code="correo_auth")
    except (socket.gaierror, ConnectionError, TimeoutError, socket.timeout, ssl.SSLError):
        raise LBMError(NO_NET, code="sin_internet")
    except smtplib.SMTPException as e:
        raise LBMError(f"El servidor de correo devolvió un error: {e}", code="correo_error")
    except OSError:
        raise LBMError(NO_NET, code="sin_internet")


def _build(cfg, subject, body, attachments):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg["user"], cfg["recipient"], subject
    msg.set_content(body)
    for p in attachments:
        p = Path(p)
        if p.exists():
            kind = ("application", "pdf") if p.suffix == ".pdf" else ("text", "csv")
            msg.add_attachment(p.read_bytes(), maintype=kind[0], subtype=kind[1], filename=p.name)
    return msg


def send_now(cfg, subject, body, attachments):
    pw = _keyring().get_password(SERVICE, cfg["user"])
    if not pw:
        raise ValidationError("Falta la contraseña del correo. Configúrela en Ajustes.")
    _smtp_send(cfg, pw, _build(cfg, subject, body, attachments))


def send_test(conn):
    cfg = _require_cfg(conn)
    send_now(cfg, "LBM digital: correo de prueba", "Si usted recibe este mensaje, el envío de informes funciona.\n\n"
             + config.FISCAL_NOTICE, [])


def _require_cfg(conn):
    cfg = get_config(conn)
    if not cfg["configured"]:
        raise ValidationError("Primero configure el correo en Ajustes (servidor, usuario, contraseña y destinatario).",
                              code="correo_no_configurado")
    return cfg


def _summary_text(rep):
    c, sm = money.format_colones, rep["sales_by_method"]
    lines = [f"Informe {'parcial' if rep.get('partial') else 'de cierre'} de caja N.º {rep['session_id']}",
             f"Apertura: {clock.format_local(rep['opened_at'])}",
             f"Cierre: {clock.format_local(rep['closed_at']) if rep.get('closed_at') else 'la caja sigue abierta'}", "",
             f"Ventas en efectivo: {c(sm['efectivo']['total'])}", f"Ventas con tarjeta: {c(sm['tarjeta']['total'])}",
             f"Ventas por SINPE Móvil: {c(sm['sinpe']['total'])}", f"TOTAL DE VENTAS: {c(rep['total_sales'])}",
             f"Total de gastos: {c(rep['expenses_total'])}", f"Resultado económico: {c(rep['economic_result'])}", "",
             f"Efectivo esperado en caja: {c(rep['expected_cash'])}"]
    if rep.get("counted_cash") is not None:
        lines += [f"Efectivo contado: {c(rep['counted_cash'])}", f"Diferencia: {c(rep['difference'])}"]
    lines += ["", "El informe completo va adjunto.", "", config.FISCAL_NOTICE]
    return "\n".join(lines)


def _attempt(conn, outbox_id, cfg, subject, body, files):
    try:
        send_now(cfg, subject, body, files)
        status, err = "enviado", None
    except LBMError as e:
        status, err = "error", e.message
    with transaction(conn):
        conn.execute("UPDATE email_outbox SET status=?, attempts=attempts+1, last_error=?, sent_at=? WHERE id=?",
                     (status, err, clock.now_iso() if status == "enviado" else None, outbox_id))
        audit.log(conn, "correo_enviado" if status == "enviado" else "correo_fallido", "email_outbox", outbox_id,
                  {"error": err} if err else None)
    return {"ok": status == "enviado", "message": ("Informe enviado correctamente a " + cfg["recipient"] + ".")
            if status == "enviado" else err}


def send_report(conn, session_id, include_csv=True):
    cfg = _require_cfg(conn)
    pdf, csvp = reports.save_report_files(conn, session_id)
    rep = reports.get_report(conn, session_id)
    with transaction(conn):
        oid = conn.execute("INSERT INTO email_outbox(session_id,recipient,status,pdf_path,csv_path,created_at) "
                           "VALUES (?,?,'pendiente',?,?,?)",
                           (session_id, cfg["recipient"], str(pdf), str(csvp) if include_csv else None,
                            clock.now_iso())).lastrowid
    subject = f"LBM digital: informe de caja {clock.local_date(rep['opened_at'])} (N.º {session_id})"
    res = _attempt(conn, oid, cfg, subject, _summary_text(rep), [pdf] + ([csvp] if include_csv else []))
    if not res["ok"]:
        res["message"] += " Quedó en la lista de envíos pendientes." if "pendientes" not in res["message"] else ""
    return res


def pending_count(conn):
    return conn.execute("SELECT COUNT(*) c FROM email_outbox WHERE status<>'enviado' AND attempts<10").fetchone()["c"]


def retry_pending(conn):
    cfg = get_config(conn)
    if not cfg["configured"]:
        return {"sent": 0, "failed": 0}
    sent = failed = 0
    for r in conn.execute("SELECT * FROM email_outbox WHERE status<>'enviado' AND attempts<10 ORDER BY id").fetchall():
        rep = reports.get_report(conn, r["session_id"])
        files = [r["pdf_path"]] + ([r["csv_path"]] if r["csv_path"] else [])
        res = _attempt(conn, r["id"], dict(cfg, recipient=r["recipient"]),
                       f"LBM digital: informe de caja {clock.local_date(rep['opened_at'])} (N.º {r['session_id']})",
                       _summary_text(rep), [f for f in files if f])
        sent, failed = sent + res["ok"], failed + (not res["ok"])
        if not res["ok"] and "internet" in res["message"]:
            break
    return {"sent": sent, "failed": failed}
