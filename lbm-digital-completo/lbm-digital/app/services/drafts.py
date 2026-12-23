"""Ventas en proceso guardadas en SQLite: sobreviven a recargas, cierres y cortes de luz."""
from .. import clock
from ..db import transaction
from ..errors import NotFoundError, ValidationError
from . import audit, money, settings

LABEL_MAX = 60


def _require(conn, draft_id):
    row = conn.execute("SELECT * FROM sale_drafts WHERE id=?", (draft_id,)).fetchone()
    if not row:
        raise NotFoundError("Esta venta ya no está en proceso (quizá ya se registró). Revise el historial.",
                            code="borrador_no_existe")
    return row


def _touch(conn, draft_id):
    conn.execute("UPDATE sale_drafts SET updated_at=? WHERE id=?", (clock.now_iso(), draft_id))


def create_draft(conn):
    with transaction(conn):
        now = clock.now_iso()
        sess = conn.execute("SELECT id FROM cash_sessions WHERE status='abierta'").fetchone()
        return conn.execute("INSERT INTO sale_drafts(session_id,created_at,updated_at) VALUES (?,?,?)",
                            (sess["id"] if sess else None, now, now)).lastrowid


def get_draft(conn, draft_id):
    d = dict(_require(conn, draft_id))
    rows = conn.execute(
        "SELECT i.*, p.stock_milli, p.sell_mode FROM sale_draft_items i "
        "LEFT JOIN products p ON p.id=i.product_id WHERE i.draft_id=? ORDER BY i.id", (draft_id,)).fetchall()
    items, total = [], 0
    for r in rows:
        sub = money.line_subtotal(r["unit_price"], r["quantity_milli"])
        total += sub
        items.append({
            "id": r["id"], "product_id": r["product_id"], "name": r["name_snapshot"],
            "quantity_milli": r["quantity_milli"], "unit_label": r["unit_label_snapshot"],
            "qty_display": money.format_quantity(r["quantity_milli"]),
            "unit_price": r["unit_price"], "price_display": money.format_colones(r["unit_price"]),
            "subtotal": sub, "subtotal_display": money.format_colones(sub),
            "is_manual": bool(r["is_manual"]),
            "allow_decimal": r["unit_label_snapshot"] is not None,
            "no_stock": (not r["is_manual"]) and r["stock_milli"] is not None
                        and r["stock_milli"] - r["quantity_milli"] < 0,
        })
    d.update(items=items, total=total, total_display=money.format_colones(total),
             count=len(items))
    return d


def list_drafts(conn, *, only_with_items=False):
    out = []
    for r in conn.execute("SELECT id FROM sale_drafts ORDER BY updated_at DESC, id DESC").fetchall():
        d = get_draft(conn, r["id"])
        if only_with_items and not d["count"]:
            continue
        out.append(d)
    return out


def add_product(conn, draft_id, product_id, quantity_milli=1000):
    with transaction(conn):
        _require(conn, draft_id)
        p = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not p:
            raise NotFoundError("No se encontró el artículo.")
        if not p["active"]:
            raise ValidationError(f"«{p['name']}» está desactivado y no se puede vender.")
        if quantity_milli <= 0:
            raise ValidationError("La cantidad debe ser mayor que cero.")
        if p["sell_mode"] == "unidad" and quantity_milli % 1000:
            raise ValidationError("Este artículo se vende por unidad: la cantidad debe ser entera.")
        ex = conn.execute("SELECT id, quantity_milli FROM sale_draft_items WHERE draft_id=? AND product_id=?",
                          (draft_id, product_id)).fetchone()
        if ex:
            new_q = ex["quantity_milli"] + quantity_milli
            if new_q > money.MAX_QTY_MILLI:
                raise ValidationError("La cantidad es demasiado grande.")
            conn.execute("UPDATE sale_draft_items SET quantity_milli=? WHERE id=?", (new_q, ex["id"]))
        else:
            conn.execute(
                "INSERT INTO sale_draft_items(draft_id,product_id,name_snapshot,quantity_milli,unit_price,"
                "unit_label_snapshot,is_manual) VALUES (?,?,?,?,?,?,0)",
                (draft_id, product_id, p["name"], quantity_milli, p["price"], p["unit_label"]))
        _touch(conn, draft_id)
    return get_draft(conn, draft_id)


def add_manual(conn, draft_id, name, quantity_milli, unit_price, unit_label=None):
    name = " ".join(str(name or "").split())
    if not name:
        raise ValidationError("Escriba el nombre del artículo.")
    if len(name) > 120:
        raise ValidationError("El nombre es demasiado largo.")
    unit_label = (unit_label or "").strip() or None
    if unit_label and len(unit_label) > 12:
        raise ValidationError("La unidad de medida es muy larga.")
    if unit_price <= 0:
        raise ValidationError("El precio debe ser mayor que cero.")
    if quantity_milli <= 0 or (not unit_label and quantity_milli % 1000):
        raise ValidationError("La cantidad no es válida.")
    with transaction(conn):
        _require(conn, draft_id)
        conn.execute(
            "INSERT INTO sale_draft_items(draft_id,product_id,name_snapshot,quantity_milli,unit_price,"
            "unit_label_snapshot,is_manual) VALUES (?,NULL,?,?,?,?,1)",
            (draft_id, name, quantity_milli, unit_price, unit_label))
        _touch(conn, draft_id)
    return get_draft(conn, draft_id)


def _item(conn, draft_id, item_id):
    row = conn.execute("SELECT * FROM sale_draft_items WHERE id=? AND draft_id=?", (item_id, draft_id)).fetchone()
    if not row:
        raise NotFoundError("Ese artículo ya no está en la venta.")
    return row


def set_item_quantity(conn, draft_id, item_id, quantity_milli):
    with transaction(conn):
        _require(conn, draft_id)
        it = _item(conn, draft_id, item_id)
        if quantity_milli <= 0:
            raise ValidationError("La cantidad debe ser mayor que cero.")
        if it["unit_label_snapshot"] is None and quantity_milli % 1000:
            raise ValidationError("Este artículo se vende por unidad: la cantidad debe ser entera.")
        conn.execute("UPDATE sale_draft_items SET quantity_milli=? WHERE id=?", (quantity_milli, item_id))
        _touch(conn, draft_id)
    return get_draft(conn, draft_id)


def remove_item(conn, draft_id, item_id):
    with transaction(conn):
        _require(conn, draft_id)
        _item(conn, draft_id, item_id)
        conn.execute("DELETE FROM sale_draft_items WHERE id=?", (item_id,))
        _touch(conn, draft_id)
    return get_draft(conn, draft_id)


def delete_draft(conn, draft_id):
    with transaction(conn):
        _require(conn, draft_id)
        conn.execute("DELETE FROM sale_drafts WHERE id=?", (draft_id,))


def cleanup(conn, keep_id=None):
    """Quita borradores vacíos (menos keep_id) y los de más de N días."""
    days = settings.get_int(conn, "draft_retention_days", 7)
    limit = clock.to_iso(clock.now_utc() - __import__("datetime").timedelta(days=days))
    with transaction(conn):
        n = conn.execute(
            "DELETE FROM sale_drafts WHERE id<>? AND (updated_at<? OR NOT EXISTS "
            "(SELECT 1 FROM sale_draft_items WHERE draft_id=sale_drafts.id))", (keep_id or 0, limit)).rowcount
        if n:
            audit.log(conn, "borradores_limpiados", "sale_drafts", None, {"cantidad": n})
    return n
