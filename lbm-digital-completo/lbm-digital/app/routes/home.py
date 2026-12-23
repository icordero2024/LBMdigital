import logging

from flask import flash, redirect, render_template, request

from . import bp
from .. import clock
from ..errors import ValidationError
from ..services import backup, cash, drafts, expenses, money, notices, products, reports
from ..web import check_pin, get_conn

log = logging.getLogger("lbm")


def form(name):
    return (request.form.get(name) or "").strip()


@bp.get("/")
def home():
    conn = get_conn()
    return render_template("home.html", notices=notices.collect(conn), summary=products.inventory_summary(conn),
                           alerts=products.stock_alerts(conn))


# ---------------- caja ----------------
@bp.get("/caja")
def caja():
    conn = get_conn()
    s = cash.get_open_session(conn)
    live = reports.session_summary(conn, s["id"]) if s else None
    last = reports.list_closed_reports(conn, 1)
    return render_template("caja.html", live=live, last=last[0] if last else None, labels=reports.MOVEMENT_LABELS)


@bp.post("/caja/abrir")
def caja_abrir():
    cash.open_cash(get_conn(), money.parse_colones(form("amount"), allow_zero=True))
    flash("Caja abierta. ¡Buen día!", "ok")
    return redirect("/vender")


@bp.get("/caja/cerrar")
def caja_cerrar():
    conn = get_conn()
    cash.require_open_session(conn)
    pend = drafts.list_drafts(conn, only_with_items=True)
    return render_template("caja_cerrar.html", pending=pend)


@bp.post("/caja/cerrar/revisar")
def caja_revisar():
    conn = get_conn()
    s = cash.require_open_session(conn)
    counted = money.parse_colones(form("counted"), allow_zero=True)
    if drafts.list_drafts(conn, only_with_items=True):
        raise ValidationError("Hay ventas en espera. Termínelas o descártelas antes de cerrar la caja.")
    live = reports.session_summary(conn, s["id"])
    return render_template("caja_revisar.html", live=live, counted=counted, diff=counted - live["expected_cash"])


@bp.post("/caja/cerrar/confirmar")
def caja_confirmar():
    conn = get_conn()
    sid = cash.close_cash(conn, money.parse_colones(form("counted"), allow_zero=True))
    warnings = []
    try:
        backup.create_backup(conn, "cierre_caja")
    except Exception:
        log.exception("Respaldo automático falló")
        warnings.append("No se pudo crear el respaldo automático. Haga uno manual en «Informes y respaldos».")
    try:
        reports.save_report_files(conn, sid)
    except Exception:
        log.exception("No se pudo guardar el informe")
        warnings.append("No se pudo guardar el archivo PDF del informe; puede descargarlo desde Informes.")
    flash("Caja cerrada y respaldo guardado." if not warnings else "Caja cerrada.", "ok")
    for w in warnings:
        flash(w, "warn")
    return redirect(f"/informes/{sid}")


@bp.post("/caja/ajuste")
def caja_ajuste():
    check_pin()
    cash.add_adjustment(get_conn(), form("direction"), money.parse_colones(form("amount")), form("reason"))
    flash("Ajuste de caja registrado.", "ok")
    return redirect("/caja")


# ---------------- gastos ----------------
@bp.get("/gastos")
def gastos():
    conn = get_conn()
    today = clock.today_local()
    d_from, d_to = request.args.get("desde") or today, request.args.get("hasta") or today
    rows = expenses.list_expenses(conn, date_from=d_from, date_to=d_to)
    return render_template("gastos.html", rows=rows, d_from=d_from, d_to=d_to, methods=expenses.METHODS,
                           total=sum(r["amount"] for r in rows),
                           total_cash=sum(r["amount"] for r in rows if r["payment_method"] == "efectivo"))


@bp.post("/gastos/nuevo")
def gasto_nuevo():
    expenses.add_expense(get_conn(), description=form("description"), amount=money.parse_colones(form("amount")),
                         payment_method=form("payment_method"), notes=form("notes"))
    flash("Gasto registrado.", "ok")
    return redirect("/gastos")


@bp.post("/gastos/<int:eid>/eliminar")
def gasto_eliminar(eid):
    expenses.delete_expense(get_conn(), eid)
    flash("Gasto eliminado.", "ok")
    return redirect("/gastos")
