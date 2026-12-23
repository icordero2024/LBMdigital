from flask import Response, flash, redirect, render_template, request

from . import bp
from ..services import cash, mailer, reports
from ..web import get_conn
from .home import form


@bp.get("/informes")
def informes():
    conn = get_conn()
    cfg = mailer.get_config(conn)
    return render_template("informes.html", rows=reports.list_closed_reports(conn), open=cash.get_open_session(conn),
                           mail=cfg, pending=mailer.pending_count(conn), tab="informes")


@bp.get("/informes/<int:sid>")
def informe(sid):
    conn = get_conn()
    return render_template("informe.html", rep=reports.get_report(conn, sid), labels=reports.MOVEMENT_LABELS,
                           mlabels=reports.METHOD_LABELS, mail=mailer.get_config(conn), tab="informes")


@bp.get("/informes/<int:sid>.pdf")
def informe_pdf(sid):
    conn = get_conn()
    pdf, _ = reports.save_report_files(conn, sid)
    return Response(pdf.read_bytes(), mimetype="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{pdf.name}"'})


@bp.get("/informes/<int:sid>.csv")
def informe_csv(sid):
    conn = get_conn()
    rep = reports.get_report(conn, sid)
    return Response(reports.sales_csv_bytes(conn, sid), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{reports.report_basename(rep)}_ventas.csv"'})


@bp.post("/informes/<int:sid>/enviar")
def informe_enviar(sid):
    res = mailer.send_report(get_conn(), sid, include_csv=form("csv") == "1")
    flash(res["message"], "ok" if res["ok"] else "error")
    return redirect(f"/informes/{sid}")


@bp.post("/informes/reintentar")
def informes_reintentar():
    res = mailer.retry_pending(get_conn())
    flash(f"Envíos pendientes: {res['sent']} enviados, {res['failed']} con error.", "ok" if not res["failed"] else "warn")
    return redirect("/informes")
