"""Gastos del día."""
from .. import clock
from ..db import transaction
from ..errors import NotFoundError, ValidationError
from . import audit, money

METHODS = {"efectivo": "Efectivo", "tarjeta": "Tarjeta", "otro": "Otro medio"}


def add_expense(conn, *, description, amount, payment_method, notes=None):
    description = " ".join(str(description or "").split())
    if not description:
        raise ValidationError("Escriba en qué se gastó.")
    if len(description) > 150:
        raise ValidationError("La descripción es demasiado larga.")
    if payment_method not in METHODS:
        raise ValidationError("Elija cómo se pagó el gasto.")
    if not isinstance(amount, int) or amount <= 0:
        raise ValidationError("El monto debe ser mayor que cero.")
    notes = (notes or "").strip() or None
    with transaction(conn):
        sess = conn.execute("SELECT id FROM cash_sessions WHERE status='abierta'").fetchone()
        if not sess:
            raise ValidationError("Primero abra la caja para registrar gastos.", code="caja_cerrada")
        eid = conn.execute(
            "INSERT INTO expenses(session_id,description,amount,payment_method,notes,created_at) "
            "VALUES (?,?,?,?,?,?)", (sess["id"], description, amount, payment_method, notes, clock.now_iso())
        ).lastrowid
        audit.log(conn, "gasto_registrado", "expenses", eid,
                  {"descripcion": description, "monto": amount, "metodo": payment_method})
        return eid


def delete_expense(conn, expense_id):
    with transaction(conn):
        row = conn.execute("SELECT * FROM expenses WHERE id=?", (expense_id,)).fetchone()
        if not row:
            raise NotFoundError("No se encontró el gasto.")
        conn.execute("DELETE FROM expenses WHERE id=?", (expense_id,))
        audit.log(conn, "gasto_eliminado", "expenses", expense_id, dict(row))


def list_expenses(conn, *, date_from=None, date_to=None, session_id=None):
    sql, args = "SELECT * FROM expenses WHERE 1=1", []
    if session_id:
        sql += " AND session_id=?"
        args.append(session_id)
    if date_from:
        sql += " AND created_at>=?"
        args.append(clock.local_day_range(date_from)[0])
    if date_to:
        sql += " AND created_at<?"
        args.append(clock.local_day_range(date_to)[1])
    rows = [dict(r) for r in conn.execute(sql + " ORDER BY created_at DESC, id DESC", args)]
    for r in rows:
        r["method_label"] = METHODS[r["payment_method"]]
        r["amount_display"] = money.format_colones(r["amount"])
    return rows
