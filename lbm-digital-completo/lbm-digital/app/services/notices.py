"""Avisos que se muestran en la pantalla de inicio."""
from .. import clock
from . import backup, cash, drafts, mailer, money, security


def collect(conn):
    out = []
    if not security.is_pin_set(conn):
        out.append({"kind": "warn", "text": "Todavía no ha creado el PIN de seguridad. Lo necesita para anular ventas y restaurar respaldos.",
                    "link": "/ajustes", "label": "Crear PIN"})
    stale = cash.stale_session_warning(conn)
    if stale:
        out.append({"kind": "warn", "text": stale, "link": "/caja/cerrar", "label": "Cerrar caja"})
    for d in drafts.list_drafts(conn, only_with_items=True):
        out.append({"kind": "info", "text": f"Tiene una venta en proceso ({d['count']} artículo(s), {d['total_display']}).",
                    "link": f"/vender?borrador={d['id']}", "label": "Continuar"})
    last = backup.last_usb_copy(conn)
    has_data = conn.execute("SELECT 1 FROM sales LIMIT 1").fetchone()
    if has_data and (not last or (clock.now_utc() - clock.parse_iso(last)).days >= 7):
        out.append({"kind": "info", "text": "No hay una copia reciente de los datos en una memoria USB (más de 7 días).",
                    "link": "/respaldos", "label": "Copiar a USB"})
    n = mailer.pending_count(conn)
    if n:
        out.append({"kind": "info", "text": f"Hay {n} informe(s) pendiente(s) de enviar por correo.",
                    "link": "/informes", "label": "Ver informes"})
    return out
