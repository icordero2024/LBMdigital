"""Ventas: registrar (todo o nada), consultar y anular."""
from datetime import datetime

from .. import clock
from ..db import transaction
from ..errors import NotFoundError, ValidationError
from . import audit, money, products
from .reports import METHOD_LABELS


def finalize_sale(conn, draft_id, method, *, cash_received=None, sinpe_name=None):
    if method not in METHOD_LABELS:
        raise ValidationError("Elija el método de pago.")
    with transaction(conn):
        sess = conn.execute("SELECT id FROM cash_sessions WHERE status='abierta'").fetchone()
        if not sess:
            raise ValidationError("Primero abra la caja.", code="caja_cerrada")
        if not conn.execute("SELECT 1 FROM sale_drafts WHERE id=?", (draft_id,)).fetchone():
            raise NotFoundError("Esta venta ya no está en proceso (quizá ya se registró). Revise el historial.",
                                code="borrador_no_existe")
        items = conn.execute("SELECT * FROM sale_draft_items WHERE draft_id=? ORDER BY id", (draft_id,)).fetchall()
        if not items:
            raise ValidationError("La venta está vacía. Agregue al menos un artículo.")
        lines, total = [], 0
        for it in items:
            if it["product_id"] is not None:
                p = conn.execute("SELECT name, active FROM products WHERE id=?", (it["product_id"],)).fetchone()
                if not p or not p["active"]:
                    raise ValidationError(f"«{it['name_snapshot']}» ya no está disponible. Quítelo de la venta.")
            sub = money.line_subtotal(it["unit_price"], it["quantity_milli"])
            total += sub
            lines.append((it, sub))
        if total <= 0:
            raise ValidationError("El total de la venta debe ser mayor que cero.")
        change = None
        if method == "efectivo":
            if not isinstance(cash_received, int):
                raise ValidationError("Escriba cuánto dinero entregó el cliente.")
            change = money.change_due(total, cash_received)
        else:
            cash_received = None
        if method == "sinpe":
            sinpe_name = " ".join(str(sinpe_name or "").split())
            if not sinpe_name:
                raise ValidationError("Escriba el nombre de la persona que hizo el SINPE.")
            if len(sinpe_name) > 80:
                raise ValidationError("El nombre es demasiado largo.")
        else:
            sinpe_name = None
        number = conn.execute("SELECT COALESCE(MAX(number),0)+1 n FROM sales").fetchone()["n"]
        sale_id = conn.execute(
            "INSERT INTO sales(number,session_id,created_at,total,payment_method,cash_received,change_given,sinpe_name) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (number, sess["id"], clock.now_iso(), total, method, cash_received, change, sinpe_name)).lastrowid
        for it, sub in lines:
            conn.execute(
                "INSERT INTO sale_items(sale_id,product_id,name_snapshot,quantity_milli,unit_label_snapshot,"
                "unit_price,subtotal,is_manual) VALUES (?,?,?,?,?,?,?,?)",
                (sale_id, it["product_id"], it["name_snapshot"], it["quantity_milli"], it["unit_label_snapshot"],
                 it["unit_price"], sub, it["is_manual"]))
            if not it["is_manual"]:  # las ventas rápidas no tocan el inventario
                products.apply_stock_delta(conn, it["product_id"], -it["quantity_milli"], "venta",
                                           sale_id=sale_id, note=f"Venta N.º {number}")
        conn.execute("DELETE FROM sale_drafts WHERE id=?", (draft_id,))
        audit.log(conn, "venta_registrada", "sales", sale_id, {"numero": number, "total": total, "metodo": method})
    return get_sale(conn, sale_id)


def _decorate_sale(conn, row):
    s = dict(row)
    s["method_label"] = METHOD_LABELS[s["payment_method"]]
    s["total_display"] = money.format_colones(s["total"])
    s["change_display"] = money.format_colones(s["change_given"]) if s["change_given"] is not None else None
    s["received_display"] = money.format_colones(s["cash_received"]) if s["cash_received"] is not None else None
    s["voided"] = s["status"] == "anulada"
    return s


def get_sale(conn, sale_id):
    row = conn.execute("SELECT * FROM sales WHERE id=?", (sale_id,)).fetchone()
    if not row:
        raise NotFoundError("No se encontró la venta.")
    s = _decorate_sale(conn, row)
    s["items"] = [dict(i, qty_display=money.format_quantity(i["quantity_milli"], i["unit_label_snapshot"]),
                       price_display=money.format_colones(i["unit_price"]),
                       subtotal_display=money.format_colones(i["subtotal"]))
                  for i in conn.execute("SELECT * FROM sale_items WHERE sale_id=? ORDER BY id", (sale_id,))]
    s["session_closed"] = conn.execute("SELECT status FROM cash_sessions WHERE id=?",
                                       (s["session_id"],)).fetchone()["status"] == "cerrada"
    return s


def get_sale_by_number(conn, number):
    row = conn.execute("SELECT id FROM sales WHERE number=?", (number,)).fetchone()
    if not row:
        raise NotFoundError(f"No existe la venta N.º {number}.")
    return get_sale(conn, row["id"])


def list_sales(conn, *, date=None, limit=300):
    sql, args = "SELECT * FROM sales", []
    if date:
        a, b = clock.local_day_range(date)
        sql += " WHERE created_at>=? AND created_at<?"
        args += [a, b]
    rows = conn.execute(sql + " ORDER BY number DESC LIMIT ?", args + [limit]).fetchall()
    out = []
    for r in rows:
        s = _decorate_sale(conn, r)
        names = [i["name_snapshot"] for i in conn.execute("SELECT name_snapshot FROM sale_items WHERE sale_id=? LIMIT 3", (r["id"],))]
        s["summary"] = ", ".join(names)
        out.append(s)
    return out


def void_sale(conn, sale_id, reason):
    """Anula una venta. El PIN se verifica antes, fuera de la transacción."""
    reason = " ".join(str(reason or "").split())
    if len(reason) < 3:
        raise ValidationError("Escriba el motivo de la anulación.")
    with transaction(conn):
        sale = conn.execute("SELECT * FROM sales WHERE id=?", (sale_id,)).fetchone()
        if not sale:
            raise NotFoundError("No se encontró la venta.")
        if sale["status"] == "anulada":
            raise ValidationError("Esa venta ya está anulada.")
        cur = conn.execute("SELECT id FROM cash_sessions WHERE status='abierta'").fetchone()
        if not cur:
            raise ValidationError("Abra la caja para poder anular ventas: la devolución se registra en la caja actual.",
                                  code="caja_cerrada")
        for it in conn.execute("SELECT * FROM sale_items WHERE sale_id=? AND product_id IS NOT NULL", (sale_id,)).fetchall():
            products.apply_stock_delta(conn, it["product_id"], it["quantity_milli"], "anulacion",
                                       sale_id=sale_id, note=f"Anulación de la venta N.º {sale['number']}")
        now = clock.now_iso()
        conn.execute("UPDATE sales SET status='anulada', voided_at=?, void_reason=?, voided_in_session_id=? WHERE id=?",
                     (now, reason, cur["id"], sale_id))
        method = sale["payment_method"]
        if sale["session_id"] == cur["id"]:
            mtype, affects, note = "devolucion_venta_actual", 0, f"Venta N.º {sale['number']} anulada: {reason}"
        else:
            mtype = "devolucion_venta_anterior"
            affects = 1 if method == "efectivo" else 0
            how = {"efectivo": "devolver el efectivo al cliente",
                   "tarjeta": "reembolsar por el datáfono",
                   "sinpe": f"reembolsar por SINPE a {sale['sinpe_name']}"}[method]
            note = f"Venta N.º {sale['number']} anulada ({reason}). Hay que {how}."
        conn.execute("INSERT INTO cash_movements(session_id,type,amount,affects_cash,related_sale_id,reason,created_at) "
                     "VALUES (?,?,?,?,?,?,?)", (cur["id"], mtype, sale["total"], affects, sale_id, note, now))
        audit.log(conn, "venta_anulada", "sales", sale_id,
                  {"numero": sale["number"], "total": sale["total"], "motivo": reason, "movimiento": mtype})
    return get_sale(conn, sale_id)
