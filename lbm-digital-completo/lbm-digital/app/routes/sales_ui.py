from flask import flash, jsonify, redirect, render_template, request

from . import bp
from ..errors import NotFoundError, ValidationError
from ..services import cash, drafts, money, products, sales
from ..web import check_pin, get_conn
from .home import form


def brief(p):
    return {k: p[k] for k in ("id", "name", "barcode", "price_display", "stock_display", "stock_status",
                              "stock_status_label", "sell_mode", "unit_label")}


# ---------------- pantalla de venta ----------------
@bp.get("/vender")
def vender():
    conn = get_conn()
    if not cash.get_open_session(conn):
        return render_template("vender_cerrada.html")
    did = request.args.get("borrador", type=int)
    current = None
    if did:
        try:
            current = drafts.get_draft(conn, did)
        except NotFoundError:
            current = None
    if not current:
        withitems = drafts.list_drafts(conn, only_with_items=True)
        current = withitems[0] if withitems else drafts.get_draft(conn, drafts.create_draft(conn))
    drafts.cleanup(conn, keep_id=current["id"])
    others = [d for d in drafts.list_drafts(conn, only_with_items=True) if d["id"] != current["id"]]
    return render_template("vender.html", draft=current, others=others)


@bp.post("/vender/nueva")
def vender_nueva():
    return redirect(f"/vender?borrador={drafts.create_draft(get_conn())}")


@bp.post("/vender/<int:did>/descartar")
def vender_descartar(did):
    drafts.delete_draft(get_conn(), did)
    flash("La venta en proceso se descartó.", "ok")
    return redirect("/vender")


# ---------------- API de la pantalla de venta ----------------
def _body():
    return request.get_json(silent=True) or {}


@bp.get("/api/buscar")
def api_buscar():
    res = products.search_products(get_conn(), request.args.get("q", ""), limit=12)
    return jsonify({"results": [brief(p) for p in res]})


@bp.post("/api/borrador/<int:did>/escanear")
def api_escanear(did):
    conn, text = get_conn(), (_body().get("text") or "").strip()
    if not text:
        return jsonify({})
    p = products.find_by_barcode(conn, text)
    if p:
        if p["sell_mode"] == "medida":
            return jsonify({"ask_quantity": brief(p)})
        return jsonify({"draft": drafts.add_product(conn, did, p["id"], 1000)})
    res = products.search_products(conn, text, limit=12)
    return jsonify({"results": [brief(x) for x in res], "not_found": not res})


@bp.post("/api/borrador/<int:did>/agregar")
def api_agregar(did):
    conn, b = get_conn(), _body()
    p = products.get_product(conn, int(b.get("product_id", 0)))
    qty = money.parse_quantity(str(b.get("quantity") or "1"), allow_decimal=p["sell_mode"] == "medida")
    return jsonify({"draft": drafts.add_product(conn, did, p["id"], qty)})


@bp.post("/api/borrador/<int:did>/manual")
def api_manual(did):
    b = _body()
    unit = (b.get("unit_label") or "").strip() or None
    qty = money.parse_quantity(str(b.get("quantity") or "1"), allow_decimal=bool(unit))
    price = money.parse_colones(str(b.get("price") or ""))
    return jsonify({"draft": drafts.add_manual(get_conn(), did, b.get("name"), qty, price, unit)})


@bp.post("/api/borrador/<int:did>/item/<int:iid>")
def api_item(did, iid):
    conn = get_conn()
    d = drafts.get_draft(conn, did)
    item = next((i for i in d["items"] if i["id"] == iid), None)
    if not item:
        raise NotFoundError("Ese artículo ya no está en la venta.")
    qty = money.parse_quantity(str(_body().get("quantity") or ""), allow_decimal=item["allow_decimal"])
    return jsonify({"draft": drafts.set_item_quantity(conn, did, iid, qty)})


@bp.delete("/api/borrador/<int:did>/item/<int:iid>")
def api_item_borrar(did, iid):
    return jsonify({"draft": drafts.remove_item(get_conn(), did, iid)})


@bp.post("/api/borrador/<int:did>/cobrar")
def api_cobrar(did):
    b = _body()
    method = b.get("method")
    received = None
    if method == "efectivo":
        try:
            received = money.parse_colones(str(b.get("cash_received") or ""))
        except ValidationError:
            raise ValidationError("Escriba cuánto dinero entregó el cliente.")
    sale = sales.finalize_sale(get_conn(), did, method, cash_received=received, sinpe_name=b.get("sinpe_name"))
    return jsonify({"sale": {"number": sale["number"], "total_display": sale["total_display"],
                             "change_display": sale["change_display"], "method": sale["payment_method"],
                             "method_label": sale["method_label"]}})


# ---------------- historial ----------------
@bp.get("/historial")
def historial():
    from .. import clock
    conn = get_conn()
    number = request.args.get("numero", type=int)
    if number:
        return redirect(f"/historial/{sales.get_sale_by_number(conn, number)['number']}")
    date = request.args.get("fecha") or clock.today_local()
    rows = sales.list_sales(conn, date=date)
    ok = [r for r in rows if not r["voided"]]
    return render_template("historial.html", rows=rows, date=date, total=sum(r["total"] for r in ok), count=len(ok))


@bp.get("/historial/<int:number>")
def venta(number):
    return render_template("venta.html", sale=sales.get_sale_by_number(get_conn(), number),
                           open_session=cash.get_open_session(get_conn()))


@bp.post("/historial/<int:number>/anular")
def venta_anular(number):
    check_pin()
    conn = get_conn()
    sale = sales.get_sale_by_number(conn, number)
    sales.void_sale(conn, sale["id"], form("reason"))
    flash(f"Venta N.º {number} anulada. El inventario fue recuperado.", "ok")
    return redirect(f"/historial/{number}")
