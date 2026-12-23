"""Exportar e importar inventario en CSV (compatible con Excel). Importar siempre pasa por una vista previa."""
import csv
import io
import json
import re
import secrets
import time

from .. import config
from ..db import normalize_text, transaction
from ..errors import LBMError, NotFoundError, ValidationError
from . import audit, money, products

HEADERS = ["nombre", "codigo_barras", "precio", "cantidad", "se_vende_por", "unidad"]
_ALIASES = {
    "nombre": "nombre", "articulo": "nombre", "producto": "nombre", "nombre_del_articulo": "nombre",
    "codigo_barras": "codigo_barras", "codigo_de_barras": "codigo_barras", "codigo": "codigo_barras",
    "precio": "precio", "precio_de_venta": "precio", "precio_venta": "precio",
    "cantidad": "cantidad", "existencias": "cantidad", "cantidad_disponible": "cantidad", "stock": "cantidad",
    "se_vende_por": "se_vende_por", "unidad": "unidad", "unidad_de_medida": "unidad",
}


def export_csv_bytes(conn):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow(HEADERS)
    for p in products.list_products(conn):
        w.writerow([p["name"], p["barcode"] or "", p["price"], money.format_quantity(p["stock_milli"]),
                    p["sell_mode"], p["unit_label"] or ""])
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def _decode(data):
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise LBMError("No se pudo leer el archivo. Guárdelo como CSV e intente de nuevo.")


def _norm_header(h):
    return re.sub(r"[^a-z0-9]+", "_", normalize_text(h)).strip("_")


def parse_import(conn, data):
    text = _decode(data)
    if not text.strip():
        raise ValidationError("El archivo está vacío.")
    first = text.splitlines()[0]
    delim = max((";", ",", "\t"), key=first.count)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    header = [_ALIASES.get(_norm_header(h)) for h in next(reader)]
    if "nombre" not in header or "precio" not in header:
        raise ValidationError("El archivo debe tener al menos las columnas «nombre» y «precio». "
                              "Use «Exportar inventario» para ver el formato.")
    existing = [dict(r) for r in conn.execute("SELECT * FROM products")]
    by_barcode = {p["barcode"]: p for p in existing if p["barcode"]}
    by_name = {}
    for p in existing:
        if p["active"]:
            by_name.setdefault(normalize_text(p["name"]), []).append(p)
    seen_codes, seen_names, rows = set(), set(), []
    for line_no, raw in enumerate(reader, start=2):
        if not any(c.strip() for c in raw):
            continue
        rec = {k: (raw[i].strip() if i < len(raw) else "") for i, k in enumerate(header) if k}
        row = {"line": line_no, "errors": [], "action": None, "product_id": None, "changes": []}
        name = rec.get("nombre", "")
        try:
            name = products._clean_name(name)
        except ValidationError as e:
            row["errors"].append(e.message)
        row["name"] = name
        code = rec.get("codigo_barras", "")
        if re.fullmatch(r"\d(?:[.,]\d+)?[eE]\+?\d+", code):
            row["errors"].append("El código de barras parece estar en notación científica (Excel lo dañó). "
                                 "Formatee esa columna como texto.")
            code = ""
        try:
            code = products._clean_barcode(code)
        except ValidationError as e:
            row["errors"].append(e.message)
            code = None
        row["barcode"] = code
        mode = normalize_text(rec.get("se_vende_por", "")) or "unidad"
        if mode not in ("unidad", "medida"):
            row["errors"].append("«se_vende_por» debe decir «unidad» o «medida».")
            mode = "unidad"
        row["sell_mode"] = mode
        try:
            row["unit_label"] = products._clean_unit(mode, rec.get("unidad", ""))
        except ValidationError as e:
            row["errors"].append(e.message)
            row["unit_label"] = None
        try:
            row["price"] = money.parse_colones(rec.get("precio", ""))
        except ValidationError as e:
            row["errors"].append("Precio: " + e.message)
            row["price"] = 0
        try:
            row["stock_milli"] = money.parse_stock(rec.get("cantidad", "") or "0", allow_decimal=(mode == "medida"))
        except ValidationError as e:
            row["errors"].append("Cantidad: " + e.message)
            row["stock_milli"] = 0
        if code:
            if code in seen_codes:
                row["errors"].append(f"El código {code} está repetido en el archivo.")
            seen_codes.add(code)
        else:
            nn = normalize_text(name)
            if nn in seen_names:
                row["errors"].append(f"«{name}» está repetido en el archivo (sin código de barras).")
            seen_names.add(nn)
        match = by_barcode.get(code) if code else None
        if not match and name:
            cands = by_name.get(normalize_text(name), [])
            if code is None:
                if len(cands) == 1:
                    match = cands[0]
                elif len(cands) > 1:
                    row["errors"].append(f"Hay varios artículos llamados «{name}»; agregue el código de barras.")
            elif cands:
                free = [p for p in cands if p["barcode"] is None]
                if len(free) == 1:
                    match = free[0]
                else:
                    row["errors"].append(f"Ya existe «{name}» con otro código de barras. Revise el archivo.")
        if not row["errors"]:
            if match:
                row["product_id"] = match["id"]
                diff = {"nombre": (match["name"], name), "código": (match["barcode"], code), "precio": (match["price"], row["price"]),
                        "forma de venta": (match["sell_mode"], mode), "unidad": (match["unit_label"], row["unit_label"]),
                        "existencias": (match["stock_milli"], row["stock_milli"]), "activo": (match["active"], 1)}
                for k, (a, b) in diff.items():
                    if a != b:
                        row["changes"].append(k)
                row["action"] = "actualizar" if row["changes"] else "sin_cambios"
            else:
                row["action"] = "crear"
        else:
            row["action"] = "error"
        rows.append(row)
    if not rows:
        raise ValidationError("El archivo no tiene artículos.")
    counts = {k: sum(1 for r in rows if r["action"] == k) for k in ("crear", "actualizar", "sin_cambios", "error")}
    return {"rows": rows, "counts": counts}


def save_preview(parsed):
    config.ensure_dirs()
    now = time.time()
    for f in config.tmp_dir().glob("import_*.json"):
        if now - f.stat().st_mtime > 86400:
            f.unlink(missing_ok=True)
    token = secrets.token_hex(8)
    (config.tmp_dir() / f"import_{token}.json").write_text(json.dumps(parsed, ensure_ascii=False), encoding="utf-8")
    return token


def load_preview(token):
    if not re.fullmatch(r"[0-9a-f]{16}", token or ""):
        raise NotFoundError("La vista previa ya no está disponible. Cargue el archivo de nuevo.")
    f = config.tmp_dir() / f"import_{token}.json"
    if not f.exists():
        raise NotFoundError("La vista previa ya no está disponible. Cargue el archivo de nuevo.")
    return json.loads(f.read_text(encoding="utf-8"))


def apply_import(conn, token):
    """Todo o nada. El PIN se verifica antes."""
    parsed = load_preview(token)
    if parsed["counts"]["error"]:
        raise ValidationError("El archivo tiene errores. Corríjalo y vuélvalo a cargar; no se importó nada.")
    created = updated = 0
    with transaction(conn):
        for r in parsed["rows"]:
            try:
                if r["action"] == "crear":
                    products.create_product(conn, name=r["name"], price=r["price"], barcode=r["barcode"],
                                            sell_mode=r["sell_mode"], unit_label=r["unit_label"],
                                            stock_milli=0, allow_duplicate_name=True)
                    pid = conn.execute("SELECT MAX(id) m FROM products").fetchone()["m"]
                    _set_stock(conn, pid, r["stock_milli"], initial=True)
                    created += 1
                elif r["action"] == "actualizar":
                    pid = r["product_id"]
                    cur = conn.execute("SELECT sell_mode FROM products WHERE id=?", (pid,)).fetchone()
                    if r["sell_mode"] == "unidad" and cur["sell_mode"] == "medida":
                        _set_stock(conn, pid, r["stock_milli"])
                    products.update_product(conn, pid, name=r["name"], barcode=r["barcode"], price=r["price"],
                                            sell_mode=r["sell_mode"], unit_label=r["unit_label"],
                                            allow_duplicate_name=True)
                    if not (r["sell_mode"] == "unidad" and cur["sell_mode"] == "medida"):
                        _set_stock(conn, pid, r["stock_milli"])
                    products.set_active(conn, pid, True)
                    updated += 1
            except (ValidationError, LBMError) as e:
                raise LBMError(f"No se pudo importar la fila {r['line']} («{r['name']}»): {e.message} "
                               "No se importó nada.")
        audit.log(conn, "inventario_importado", "products", None,
                  {"creados": created, "actualizados": updated, "sin_cambios": parsed["counts"]["sin_cambios"]})
    (config.tmp_dir() / f"import_{token}.json").unlink(missing_ok=True)
    return {"creados": created, "actualizados": updated, "sin_cambios": parsed["counts"]["sin_cambios"]}


def _set_stock(conn, pid, new_milli, initial=False):
    cur = conn.execute("SELECT stock_milli FROM products WHERE id=?", (pid,)).fetchone()["stock_milli"]
    if new_milli != cur:
        products.apply_stock_delta(conn, pid, new_milli - cur, "importacion", note="Importación de inventario")
