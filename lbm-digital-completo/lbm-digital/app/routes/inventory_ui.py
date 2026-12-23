from flask import Response, flash, redirect, render_template, request

from . import bp
from .. import clock
from ..errors import ConflictError, LBMError, NotFoundError, ValidationError
from ..services import inventory_io, money, products, settings
from ..web import check_pin, get_conn
from .home import form


@bp.get("/inventario")
def inventario():
    conn = get_conn()
    q, estado = request.args.get("q", "").strip(), request.args.get("estado", "")
    inactive = request.args.get("inactivos") == "1"
    if q:
        rows = products.search_products(conn, q, include_inactive=inactive, limit=200)
    else:
        rows = products.list_products(conn, include_inactive=inactive)
    if estado in ("poco", "agotado", "negativo"):
        rows = [r for r in rows if r["stock_status"] == estado]
    return render_template("inventario.html", rows=rows, q=q, estado=estado, inactive=inactive,
                           summary=products.inventory_summary(conn))


def _render_form(product=None, values=None, dup=False):
    conn = get_conn()
    default_min = money.format_quantity(settings.get_int(conn, "low_stock_default_milli", 3000))
    return render_template("articulo_form.html", p=product, f=values or {}, dup=dup, default_min=default_min)


def _parse(mode_default="unidad"):
    mode = form("sell_mode") or mode_default
    dec = mode == "medida"
    data = {"name": form("name"), "barcode": form("barcode") or None, "price": money.parse_colones(form("price")),
            "sell_mode": mode, "unit_label": form("unit_label") or None}
    data["min_stock_milli"] = money.parse_stock(form("min_stock"), allow_decimal=dec) if form("min_stock") else None
    return data, dec


@bp.route("/inventario/nuevo", methods=["GET", "POST"])
def articulo_nuevo():
    if request.method == "GET":
        return _render_form()
    conn = get_conn()
    try:
        data, dec = _parse()
        stock = money.parse_stock(form("stock") or "0", allow_decimal=dec)
        p = products.create_product(conn, stock_milli=stock, allow_duplicate_name=form("allow_dup") == "1", **data)
    except ConflictError as e:
        if e.code == "nombre_duplicado":
            flash(e.message, "warn")
            return _render_form(values=request.form, dup=True)
        flash(e.message, "error")
        return _render_form(values=request.form)
    except LBMError as e:
        flash(e.message, "error")
        return _render_form(values=request.form)
    flash(f"«{p['name']}» se guardó en el inventario.", "ok")
    return redirect("/inventario" if form("then") != "otro" else "/inventario/nuevo")


@bp.route("/inventario/<int:pid>/editar", methods=["GET", "POST"])
def articulo_editar(pid):
    conn = get_conn()
    p = products.get_product(conn, pid)
    if request.method == "GET":
        return _render_form(product=p)
    try:
        data, _ = _parse()
        if data["min_stock_milli"] is None:
            data.pop("min_stock_milli")
        products.update_product(conn, pid, allow_duplicate_name=form("allow_dup") == "1", **data)
    except ConflictError as e:
        flash(e.message, "warn" if e.code == "nombre_duplicado" else "error")
        return _render_form(product=p, values=request.form, dup=e.code == "nombre_duplicado")
    except LBMError as e:
        flash(e.message, "error")
        return _render_form(product=p, values=request.form)
    flash("Cambios guardados.", "ok")
    return redirect("/inventario")


@bp.post("/inventario/<int:pid>/existencias")
def articulo_existencias(pid):
    conn = get_conn()
    p = products.get_product(conn, pid)
    new = money.parse_stock(form("stock"), allow_decimal=p["sell_mode"] == "medida")
    products.adjust_stock(conn, pid, new_stock_milli=new, note=form("note"))
    flash("Existencias corregidas.", "ok")
    return redirect(f"/inventario/{pid}/editar")


@bp.post("/inventario/<int:pid>/eliminar")
def articulo_eliminar(pid):
    res = products.remove_product(get_conn(), pid)
    if res["action"] == "eliminado":
        flash(f"«{res['name']}» se eliminó.", "ok")
    else:
        flash(f"«{res['name']}» se desactivó (no se elimina porque {res['reason']}). Ya no aparece al vender.", "ok")
    return redirect("/inventario")


@bp.post("/inventario/<int:pid>/activar")
def articulo_activar(pid):
    products.set_active(get_conn(), pid, form("active") == "1")
    flash("Listo.", "ok")
    return redirect(request.referrer or "/inventario")


@bp.get("/inventario/exportar.csv")
def inventario_exportar():
    data = inventory_io.export_csv_bytes(get_conn())
    name = f"inventario_{clock.today_local()}.csv"
    return Response(data, mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.route("/inventario/importar", methods=["GET", "POST"])
def inventario_importar():
    if request.method == "GET":
        return render_template("importar.html", parsed=None, token=None)
    f = request.files.get("file")
    if not f or not f.filename:
        raise ValidationError("Elija el archivo CSV que desea importar.")
    parsed = inventory_io.parse_import(get_conn(), f.read())
    return render_template("importar.html", parsed=parsed, token=inventory_io.save_preview(parsed))


@bp.post("/inventario/importar/aplicar")
def inventario_importar_aplicar():
    check_pin()
    res = inventory_io.apply_import(get_conn(), form("token"))
    flash(f"Importación lista: {res['creados']} creados, {res['actualizados']} actualizados, "
          f"{res['sin_cambios']} sin cambios.", "ok")
    return redirect("/inventario")
