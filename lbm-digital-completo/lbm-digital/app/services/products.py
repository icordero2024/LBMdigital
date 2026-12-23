"""Inventario: crear, consultar, editar, buscar, ajustar existencias, desactivar/eliminar."""
import json
import sqlite3

from .. import clock
from ..db import normalize_text, transaction
from ..errors import ConflictError, NotFoundError, ValidationError
from . import audit, money, settings

MAX_PRICE = money.MAX_COLONES
_UPDATABLE = ("name", "barcode", "price", "sell_mode", "unit_label", "min_stock_milli")

STATUS_LABELS = {
    "negativo": "Vendido sin existencias",
    "agotado": "Agotado",
    "poco": "Quedan pocas",
    "ok": "Disponible",
}


def stock_status(stock_milli, min_stock_milli):
    if stock_milli < 0:
        return "negativo"
    if stock_milli == 0:
        return "agotado"
    if stock_milli <= min_stock_milli:
        return "poco"
    return "ok"


def _decorate(row):
    d = dict(row)
    d["stock_status"] = stock_status(d["stock_milli"], d["min_stock_milli"])
    d["stock_status_label"] = STATUS_LABELS[d["stock_status"]]
    d["stock_display"] = money.format_quantity(d["stock_milli"], d["unit_label"])
    d["price_display"] = money.format_colones(d["price"])
    return d


# ---------- validaciones ----------
def _int(value, label):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{label} no es válido.")
    return value


def _clean_name(name):
    n = " ".join(str(name or "").split())
    if not n:
        raise ValidationError("Escriba el nombre del artículo.", field="name")
    if len(n) > 120:
        raise ValidationError("El nombre es demasiado largo (máximo 120 letras).", field="name")
    return n


def _clean_barcode(barcode):
    if barcode is None:
        return None
    b = str(barcode).strip()
    if not b:
        return None
    if len(b) > 64 or any(ch.isspace() for ch in b):
        raise ValidationError("El código de barras no debe tener espacios ni más de 64 caracteres.",
                              field="barcode")
    return b


def _clean_price(price):
    p = _int(price, "El precio")
    if p <= 0:
        raise ValidationError("El precio debe ser mayor que cero.", field="price")
    if p > MAX_PRICE:
        raise ValidationError("El precio es demasiado grande.", field="price")
    return p


def _clean_unit(sell_mode, unit_label):
    if sell_mode not in ("unidad", "medida"):
        raise ValidationError("Elija cómo se vende el artículo: por unidad o por medida.", field="sell_mode")
    if sell_mode == "unidad":
        return None
    u = (unit_label or "").strip()
    if not u:
        raise ValidationError("Indique la unidad de medida (por ejemplo: m, kg).", field="unit_label")
    if len(u) > 12:
        raise ValidationError("La unidad de medida es muy larga (máximo 12 letras).", field="unit_label")
    return u


def _check_qty_for_mode(sell_mode, milli, label):
    _int(milli, label)
    if sell_mode == "unidad" and milli % 1000 != 0:
        raise ValidationError(f"{label} debe ser un número entero porque el artículo se vende por unidad.")


def _get_row(conn, product_id):
    row = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    if not row:
        raise NotFoundError("No se encontró el artículo.")
    return row


def _barcode_conflict(conn, barcode, exclude_id=None):
    if barcode is None:
        return
    row = conn.execute("SELECT id, name, active FROM products WHERE barcode=? AND id<>?",
                       (barcode, exclude_id or 0)).fetchone()
    if row:
        extra = " (está desactivado; puede reactivarlo)" if not row["active"] else ""
        raise ConflictError(f"El código de barras {barcode} ya lo usa «{row['name']}»{extra}.",
                            code="codigo_duplicado", product_id=row["id"], field="barcode")


def _name_conflict(conn, name, exclude_id=None):
    row = conn.execute("SELECT id, name FROM products WHERE active=1 AND norm(name)=? AND id<>?",
                       (normalize_text(name), exclude_id or 0)).fetchone()
    if row:
        raise ConflictError(f"Ya existe un artículo llamado «{row['name']}». "
                            "¿Seguro que quiere crear otro con el mismo nombre?",
                            code="nombre_duplicado", product_id=row["id"], field="name")


# ---------- crear / editar ----------
def create_product(conn, *, name, price, barcode=None, sell_mode="unidad", unit_label=None,
                   stock_milli=0, min_stock_milli=None, allow_duplicate_name=False):
    name = _clean_name(name)
    barcode = _clean_barcode(barcode)
    price = _clean_price(price)
    unit_label = _clean_unit(sell_mode, unit_label)
    _check_qty_for_mode(sell_mode, stock_milli, "Las existencias")
    with transaction(conn):
        if min_stock_milli is None:
            min_stock_milli = settings.get_int(conn, "low_stock_default_milli", 3000)
        if _int(min_stock_milli, "El mínimo de existencias") < 0:
            raise ValidationError("El mínimo de existencias no puede ser negativo.")
        _check_qty_for_mode(sell_mode, min_stock_milli, "El mínimo de existencias")
        _barcode_conflict(conn, barcode)
        if not allow_duplicate_name:
            _name_conflict(conn, name)
        now = clock.now_iso()
        try:
            cur = conn.execute(
                "INSERT INTO products(name,barcode,price,sell_mode,unit_label,stock_milli,"
                "min_stock_milli,active,created_at,updated_at) VALUES (?,?,?,?,?,?,?,1,?,?)",
                (name, barcode, price, sell_mode, unit_label, stock_milli, min_stock_milli, now, now))
        except sqlite3.IntegrityError:
            _barcode_conflict(conn, barcode)
            raise
        pid = cur.lastrowid
        if stock_milli:
            conn.execute("INSERT INTO inventory_movements(product_id,type,delta_milli,created_at,note) "
                         "VALUES (?,?,?,?,?)", (pid, "inicial", stock_milli, now, "Existencia inicial"))
        audit.log(conn, "producto_creado", "products", pid,
                  {"nombre": name, "precio": price, "codigo": barcode, "se_vende_por": sell_mode})
        return _decorate(_get_row(conn, pid))


def update_product(conn, product_id, *, allow_duplicate_name=False, **changes):
    unknown = set(changes) - set(_UPDATABLE)
    if unknown:
        raise TypeError(f"Campos no editables: {sorted(unknown)}")
    with transaction(conn):
        cur = _get_row(conn, product_id)
        new = dict(cur)
        if "name" in changes:
            new["name"] = _clean_name(changes["name"])
        if "barcode" in changes:
            new["barcode"] = _clean_barcode(changes["barcode"])
        if "price" in changes:
            new["price"] = _clean_price(changes["price"])
        for k in ("sell_mode", "unit_label", "min_stock_milli"):
            if k in changes:
                new[k] = changes[k]
        new["unit_label"] = _clean_unit(new["sell_mode"], new["unit_label"])
        if _int(new["min_stock_milli"], "El mínimo de existencias") < 0:
            raise ValidationError("El mínimo de existencias no puede ser negativo.")
        if new["sell_mode"] != cur["sell_mode"] and cur["stock_milli"] % 1000 != 0:
            raise ValidationError("Primero corrija las existencias a un número entero "
                                  "para poder vender este artículo por unidad.")
        _check_qty_for_mode(new["sell_mode"], new["min_stock_milli"], "El mínimo de existencias")
        if new["barcode"] != cur["barcode"]:
            _barcode_conflict(conn, new["barcode"], exclude_id=product_id)
        if normalize_text(new["name"]) != normalize_text(cur["name"]) and not allow_duplicate_name:
            _name_conflict(conn, new["name"], exclude_id=product_id)
        diff = {k: [cur[k], new[k]] for k in _UPDATABLE if cur[k] != new[k]}
        if diff:
            conn.execute(
                "UPDATE products SET name=?,barcode=?,price=?,sell_mode=?,unit_label=?,"
                "min_stock_milli=?,updated_at=? WHERE id=?",
                (new["name"], new["barcode"], new["price"], new["sell_mode"], new["unit_label"],
                 new["min_stock_milli"], clock.now_iso(), product_id))
            audit.log(conn, "producto_editado", "products", product_id, diff)
        return _decorate(_get_row(conn, product_id))


# ---------- existencias ----------
def apply_stock_delta(conn, product_id, delta_milli, movement_type, *, sale_id=None, note=None):
    """Mueve existencias y deja rastro. Puede dejar el saldo negativo (nunca se bloquea una venta).
    Debe llamarse dentro de la transacción de la operación que lo origina."""
    if not conn.in_transaction:
        raise RuntimeError("apply_stock_delta debe usarse dentro de una transacción.")
    _int(delta_milli, "La cantidad")
    row = _get_row(conn, product_id)
    if row["sell_mode"] == "unidad" and delta_milli % 1000 != 0:
        raise ValidationError("Este artículo se vende por unidad: la cantidad debe ser entera.")
    now = clock.now_iso()
    conn.execute("UPDATE products SET stock_milli=stock_milli+?, updated_at=? WHERE id=?",
                 (delta_milli, now, product_id))
    conn.execute("INSERT INTO inventory_movements(product_id,type,delta_milli,sale_id,created_at,note) "
                 "VALUES (?,?,?,?,?,?)", (product_id, movement_type, delta_milli, sale_id, now, note))


def adjust_stock(conn, product_id, *, new_stock_milli, note=None):
    """Corrección manual de existencias (conteo físico)."""
    with transaction(conn):
        row = _get_row(conn, product_id)
        _check_qty_for_mode(row["sell_mode"], new_stock_milli, "Las existencias")
        delta = new_stock_milli - row["stock_milli"]
        if delta != 0:
            apply_stock_delta(conn, product_id, delta, "ajuste",
                              note=(note or "").strip() or "Corrección de existencias")
            audit.log(conn, "existencias_ajustadas", "products", product_id,
                      {"antes": row["stock_milli"], "despues": new_stock_milli})
        return _decorate(_get_row(conn, product_id))


# ---------- eliminar / desactivar ----------
def set_active(conn, product_id, active):
    with transaction(conn):
        row = _get_row(conn, product_id)
        if bool(row["active"]) != bool(active):
            if active:
                _barcode_conflict(conn, row["barcode"], exclude_id=product_id)
            conn.execute("UPDATE products SET active=?, updated_at=? WHERE id=?",
                         (1 if active else 0, clock.now_iso(), product_id))
            audit.log(conn, "producto_reactivado" if active else "producto_desactivado",
                      "products", product_id, {"nombre": row["name"]})
        return _decorate(_get_row(conn, product_id))


def remove_product(conn, product_id):
    """Elimina si nunca se vendió; si tiene ventas (o está en una venta en espera), lo desactiva.
    Devuelve {'action': 'eliminado'|'desactivado', 'reason': ...}."""
    with transaction(conn):
        row = _get_row(conn, product_id)
        sold = conn.execute("SELECT 1 FROM sale_items WHERE product_id=? LIMIT 1", (product_id,)).fetchone()
        in_draft = conn.execute("SELECT 1 FROM sale_draft_items WHERE product_id=? LIMIT 1",
                                (product_id,)).fetchone()
        if sold or in_draft:
            set_active(conn, product_id, False)
            reason = ("tiene ventas registradas; se conserva para mantener el historial" if sold
                      else "está en una venta en espera")
            return {"action": "desactivado", "reason": reason, "name": row["name"]}
        movements = [dict(m) for m in conn.execute(
            "SELECT type,delta_milli,created_at,note FROM inventory_movements WHERE product_id=?",
            (product_id,))]
        conn.execute("DELETE FROM inventory_movements WHERE product_id=?", (product_id,))
        conn.execute("DELETE FROM products WHERE id=?", (product_id,))
        audit.log(conn, "producto_eliminado", "products", product_id,
                  {"articulo": dict(row), "movimientos": movements})
        return {"action": "eliminado", "reason": "nunca se vendió", "name": row["name"]}


# ---------- consultas ----------
def get_product(conn, product_id):
    return _decorate(_get_row(conn, product_id))


def find_by_barcode(conn, code, *, include_inactive=False):
    code = _clean_barcode(code)
    if code is None:
        return None
    sql = "SELECT * FROM products WHERE barcode=?" + ("" if include_inactive else " AND active=1")
    row = conn.execute(sql, (code,)).fetchone()
    return _decorate(row) if row else None


def _like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_products(conn, text, *, include_inactive=False, limit=30):
    """Busca por nombre (sin importar tildes ni mayúsculas, todas las palabras) o por código de barras."""
    text = (text or "").strip()
    if not text:
        return []
    words = normalize_text(text).split()
    name_clause = " AND ".join("norm(name) LIKE ? ESCAPE '\\'" for _ in words)
    params = [f"%{_like_escape(w)}%" for w in words]
    active_sql = "" if include_inactive else " AND active=1"
    sql = (f"SELECT * FROM products WHERE (({name_clause}) OR barcode LIKE ? ESCAPE '\\'){active_sql} "
           "ORDER BY (barcode = ?) DESC, (norm(name) LIKE ? ESCAPE '\\') DESC, norm(name) LIMIT ?")
    params += [f"{_like_escape(text)}%", text, f"{_like_escape(words[0])}%", limit]
    return [_decorate(r) for r in conn.execute(sql, params)]


def list_products(conn, *, include_inactive=False, status=None):
    sql = "SELECT * FROM products" + ("" if include_inactive else " WHERE active=1") + " ORDER BY norm(name)"
    rows = [_decorate(r) for r in conn.execute(sql)]
    if status:
        rows = [r for r in rows if r["stock_status"] == status]
    return rows


def stock_alerts(conn):
    items = list_products(conn)
    return {
        "poco": [p for p in items if p["stock_status"] == "poco"],
        "agotados": [p for p in items if p["stock_status"] == "agotado"],
        "negativos": [p for p in items if p["stock_status"] == "negativo"],
    }


def inventory_summary(conn):
    a = stock_alerts(conn)
    total = conn.execute("SELECT COUNT(*) c FROM products WHERE active=1").fetchone()["c"]
    return {"total": total, "poco": len(a["poco"]), "agotados": len(a["agotados"]),
            "negativos": len(a["negativos"])}
