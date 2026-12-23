"""Apertura y cierre de caja, ajustes de efectivo."""
import json

from .. import clock
from ..db import transaction
from ..errors import ConflictError, ValidationError
from . import audit, money, reports


def get_open_session(conn):
    row = conn.execute("SELECT * FROM cash_sessions WHERE status='abierta'").fetchone()
    return dict(row) if row else None


def require_open_session(conn):
    s = get_open_session(conn)
    if not s:
        raise ValidationError("Primero abra la caja.", code="caja_cerrada")
    return s


def open_cash(conn, opening_amount):
    if not isinstance(opening_amount, int) or opening_amount < 0:
        raise ValidationError("El fondo inicial no es válido.")
    with transaction(conn):
        cur = get_open_session(conn)
        if cur:
            raise ConflictError(f"Ya hay una caja abierta desde {clock.format_local(cur['opened_at'])}.")
        sid = conn.execute("INSERT INTO cash_sessions(opened_at,opening_amount) VALUES (?,?)",
                           (clock.now_iso(), opening_amount)).lastrowid
        audit.log(conn, "caja_abierta", "cash_sessions", sid, {"fondo": opening_amount})
        return sid


def stale_session_warning(conn):
    s = get_open_session(conn)
    if s and clock.local_date(s["opened_at"]) != clock.today_local():
        return f"La caja sigue abierta desde el {clock.format_local(s['opened_at'])}. ¿Olvidó cerrarla?"
    return None


def close_cash(conn, counted_cash):
    if not isinstance(counted_cash, int) or counted_cash < 0:
        raise ValidationError("El efectivo contado no es válido.")
    with transaction(conn):
        s = require_open_session(conn)
        conn.execute("DELETE FROM sale_drafts WHERE NOT EXISTS "
                     "(SELECT 1 FROM sale_draft_items WHERE draft_id=sale_drafts.id)")
        pending = conn.execute("SELECT COUNT(*) c FROM sale_drafts").fetchone()["c"]
        if pending:
            raise ValidationError(f"Hay {pending} venta(s) en espera. Termínelas o descártelas antes de cerrar la caja.",
                                  code="ventas_en_espera")
        rep = reports.session_summary(conn, s["id"])
        now = clock.now_iso()
        rep.update(closed_at=now, counted_cash=counted_cash, difference=counted_cash - rep["expected_cash"])
        conn.execute("UPDATE cash_sessions SET status='cerrada', closed_at=?, expected_cash=?, counted_cash=?, "
                     "difference=?, report_snapshot=? WHERE id=?",
                     (now, rep["expected_cash"], counted_cash, rep["difference"],
                      json.dumps(rep, ensure_ascii=False), s["id"]))
        audit.log(conn, "caja_cerrada", "cash_sessions", s["id"],
                  {"esperado": rep["expected_cash"], "contado": counted_cash, "diferencia": rep["difference"]})
        return s["id"]


def add_adjustment(conn, direction, amount, reason):
    """Ajuste manual de efectivo. El PIN se verifica antes, fuera de la transacción."""
    if direction not in ("entrada", "salida"):
        raise ValidationError("Elija si entra o sale dinero.")
    if not isinstance(amount, int) or amount <= 0:
        raise ValidationError("El monto debe ser mayor que cero.")
    reason = " ".join(str(reason or "").split())
    if len(reason) < 3:
        raise ValidationError("Escriba el motivo del ajuste.")
    with transaction(conn):
        s = require_open_session(conn)
        mid = conn.execute("INSERT INTO cash_movements(session_id,type,amount,affects_cash,reason,created_at) "
                           "VALUES (?,?,?,1,?,?)", (s["id"], f"ajuste_manual_{direction}", amount, reason, clock.now_iso())
                           ).lastrowid
        audit.log(conn, "ajuste_caja", "cash_movements", mid, {"tipo": direction, "monto": amount, "motivo": reason})
        return mid
