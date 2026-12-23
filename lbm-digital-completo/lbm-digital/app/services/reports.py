"""Resumen de una sesión de caja, informe PDF y CSV de ventas. Son documentos de control interno."""
import csv
import io
import json
from pathlib import Path

from .. import clock, config
from ..errors import NotFoundError
from . import money

METHODS = ("efectivo", "tarjeta", "sinpe")
METHOD_LABELS = {"efectivo": "Efectivo", "tarjeta": "Tarjeta", "sinpe": "SINPE Móvil"}
MOVEMENT_LABELS = {
    "devolucion_venta_anterior": "Devolución de venta anterior",
    "devolucion_venta_actual": "Venta anulada en este turno (informativo)",
    "ajuste_manual_entrada": "Ajuste: entra dinero",
    "ajuste_manual_salida": "Ajuste: sale dinero",
}
_SIGN = {"devolucion_venta_anterior": -1, "ajuste_manual_entrada": 1, "ajuste_manual_salida": -1,
         "devolucion_venta_actual": 0}


def session_summary(conn, session_id):
    s = conn.execute("SELECT * FROM cash_sessions WHERE id=?", (session_id,)).fetchone()
    if not s:
        raise NotFoundError("No se encontró esa caja.")
    by_method = {m: {"total": 0, "count": 0} for m in METHODS}
    for r in conn.execute("SELECT payment_method m, COUNT(*) c, SUM(total) t FROM sales "
                          "WHERE session_id=? AND status='completada' GROUP BY payment_method", (session_id,)):
        by_method[r["m"]] = {"total": r["t"], "count": r["c"]}
    total_sales = sum(v["total"] for v in by_method.values())
    sales_count = sum(v["count"] for v in by_method.values())

    expenses = [dict(r) for r in conn.execute(
        "SELECT id,description,amount,payment_method,notes,created_at FROM expenses "
        "WHERE session_id=? ORDER BY created_at,id", (session_id,))]
    exp_cash = sum(e["amount"] for e in expenses if e["payment_method"] == "efectivo")
    exp_total = sum(e["amount"] for e in expenses)

    movements = [dict(r) for r in conn.execute(
        "SELECT m.id,m.type,m.amount,m.affects_cash,m.reason,m.created_at,m.related_sale_id,"
        "s.number AS sale_number, s.payment_method AS sale_method FROM cash_movements m "
        "LEFT JOIN sales s ON s.id=m.related_sale_id WHERE m.session_id=? ORDER BY m.created_at,m.id",
        (session_id,))]
    cash_effect = sum(_SIGN[m["type"]] * m["amount"] for m in movements if m["affects_cash"])
    refunds_prior = sum(m["amount"] for m in movements if m["type"] == "devolucion_venta_anterior")

    items = [dict(r) for r in conn.execute(
        "SELECT si.name_snapshot AS name, si.unit_label_snapshot AS unit_label, si.is_manual AS is_manual, "
        "SUM(si.quantity_milli) AS qty_milli, SUM(si.subtotal) AS total FROM sale_items si "
        "JOIN sales s ON s.id=si.sale_id WHERE s.session_id=? AND s.status='completada' "
        "GROUP BY CASE WHEN si.product_id IS NULL THEN 'M:'||lower(si.name_snapshot) "
        "ELSE 'P:'||si.product_id END, si.unit_label_snapshot ORDER BY total DESC, name", (session_id,))]

    voided = [dict(r) for r in conn.execute(
        "SELECT number,total,payment_method,created_at,voided_at,void_reason FROM sales "
        "WHERE session_id=? AND status='anulada' AND voided_in_session_id=? ORDER BY number",
        (session_id, session_id))]

    expected = s["opening_amount"] + by_method["efectivo"]["total"] - exp_cash + cash_effect
    return {
        "session_id": session_id, "opened_at": s["opened_at"], "closed_at": s["closed_at"],
        "opening_amount": s["opening_amount"], "sales_by_method": by_method,
        "total_sales": total_sales, "sales_count": sales_count,
        "expenses": expenses, "expenses_cash": exp_cash, "expenses_other": exp_total - exp_cash,
        "expenses_total": exp_total, "movements": movements, "movements_cash_effect": cash_effect,
        "refunds_prior_total": refunds_prior, "items": items, "voided_sales": voided,
        "expected_cash": expected,
        "economic_result": total_sales - exp_total,
        "net_result": total_sales - exp_total - refunds_prior,
    }


def get_report(conn, session_id):
    """Informe de una caja: el snapshot inmutable si está cerrada, o el resumen en vivo si sigue abierta."""
    s = conn.execute("SELECT * FROM cash_sessions WHERE id=?", (session_id,)).fetchone()
    if not s:
        raise NotFoundError("No se encontró ese informe.")
    if s["status"] == "cerrada":
        rep = json.loads(s["report_snapshot"])
        rep["partial"] = False
    else:
        rep = session_summary(conn, session_id)
        rep["partial"] = True
    rep["session_id"] = session_id
    return rep


def report_basename(rep):
    d = clock.to_local(rep["opened_at"]).strftime("%Y-%m-%d")
    return f"Cierre_caja_{d}_No{rep['session_id']}" if not rep.get("partial") else f"Parcial_caja_{d}_No{rep['session_id']}"


# ---------------- PDF ----------------
def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    fdir = Path(__file__).resolve().parent.parent / "static" / "fonts"
    try:
        if "LBM" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("LBM", str(fdir / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("LBM-B", str(fdir / "DejaVuSans-Bold.ttf")))
        return "LBM", "LBM-B", True
    except Exception:
        return "Helvetica", "Helvetica-Bold", False


def build_pdf(rep, path):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    fn, fb, ttf = _fonts()

    def c(n):
        t = money.format_colones(n).replace("\u00a0", " ")
        return t if ttf else t.replace("₡", "CRC ")

    def dt(iso):
        return clock.format_local(iso) if iso else "—"

    st = {
        "t": ParagraphStyle("t", fontName=fb, fontSize=18, spaceAfter=2),
        "s": ParagraphStyle("s", fontName=fn, fontSize=9.5, textColor=colors.HexColor("#555555"), spaceAfter=8),
        "h": ParagraphStyle("h", fontName=fb, fontSize=12, spaceBefore=12, spaceAfter=4, textColor=colors.HexColor("#1f3a5f")),
        "n": ParagraphStyle("n", fontName=fn, fontSize=9),
    }

    def table(rows, widths, right_cols=(), bold_last=False, header=False):
        t = Table(rows, colWidths=widths, repeatRows=1 if header else 0)
        style = [("FONTNAME", (0, 0), (-1, -1), fn), ("FONTSIZE", (0, 0), (-1, -1), 9),
                 ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#cccccc")),
                 ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                 ("VALIGN", (0, 0), (-1, -1), "TOP")]
        for col in right_cols:
            style.append(("ALIGN", (col, 0), (col, -1), "RIGHT"))
        if header:
            style += [("FONTNAME", (0, 0), (-1, 0), fb), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2f7"))]
        if bold_last:
            style += [("FONTNAME", (0, -1), (-1, -1), fb)]
        t.setStyle(TableStyle(style))
        return t

    W = 180 * mm
    title = "Informe parcial de caja (la caja sigue abierta)" if rep.get("partial") else "Informe de cierre de caja"
    story = [Paragraph(title, st["t"]),
             Paragraph(f"LBM digital · Caja N.º {rep['session_id']} · Apertura: {dt(rep['opened_at'])} · "
                       f"Cierre: {dt(rep.get('closed_at'))}", st["s"])]

    sm = rep["sales_by_method"]
    story += [Paragraph("Ventas por método de pago", st["h"]),
              table([["Método", "Ventas", "Total"]] +
                    [[METHOD_LABELS[m], str(sm[m]["count"]), c(sm[m]["total"])] for m in METHODS] +
                    [["Total general", str(rep["sales_count"]), c(rep["total_sales"])]],
                    [W * .5, W * .2, W * .3], (1, 2), True, True)]

    rows = [["Fondo inicial", c(rep["opening_amount"])],
            ["+ Ventas en efectivo", c(sm["efectivo"]["total"])],
            ["− Gastos pagados en efectivo", c(rep["expenses_cash"])],
            ["± Ajustes y devoluciones en efectivo", c(rep["movements_cash_effect"])],
            ["= Efectivo esperado en caja", c(rep["expected_cash"])]]
    if rep.get("counted_cash") is not None:
        d = rep["difference"]
        rows += [["Efectivo contado", c(rep["counted_cash"])],
                 ["Diferencia " + ("(sobrante)" if d > 0 else "(faltante)" if d < 0 else "(cuadra)"), c(d)]]
    story += [Paragraph("Efectivo físico en la caja", st["h"]), table(rows, [W * .7, W * .3], (1,), True)]

    story += [Paragraph("Resultado económico del día", st["h"]),
              table([["Ventas totales", c(rep["total_sales"])], ["− Todos los gastos", c(rep["expenses_total"])],
                     ["= Resultado económico", c(rep["economic_result"])]], [W * .7, W * .3], (1,), True),
              Paragraph("Este resultado no es lo mismo que el efectivo en caja: incluye tarjeta, SINPE y gastos "
                        "por otros medios.", st["n"])]

    story.append(Paragraph("Gastos", st["h"]))
    if rep["expenses"]:
        story.append(table([["Hora", "Descripción", "Medio", "Monto"]] +
                           [[clock.format_local(e["created_at"]).split(" ", 1)[1], e["description"],
                             {"efectivo": "Efectivo", "tarjeta": "Tarjeta", "otro": "Otro"}[e["payment_method"]],
                             c(e["amount"])] for e in rep["expenses"]],
                           [W * .15, W * .5, W * .15, W * .2], (3,), False, True))
    else:
        story.append(Paragraph("Sin gastos registrados.", st["n"]))

    story.append(Paragraph("Ajustes y devoluciones de ventas anteriores", st["h"]))
    if rep["movements"]:
        story.append(table([["Tipo", "Detalle", "Afecta efectivo", "Monto"]] +
                           [[MOVEMENT_LABELS[m["type"]], m["reason"], "Sí" if m["affects_cash"] else "No", c(m["amount"])]
                            for m in rep["movements"]], [W * .28, W * .42, W * .13, W * .17], (3,), False, True))
    else:
        story.append(Paragraph("Sin ajustes ni devoluciones.", st["n"]))

    if rep["voided_sales"]:
        story.append(Paragraph("Ventas anuladas en este turno", st["h"]))
        story.append(table([["N.º", "Total", "Motivo"]] + [[str(v["number"]), c(v["total"]), v["void_reason"]]
                           for v in rep["voided_sales"]], [W * .12, W * .2, W * .68], (1,), False, True))

    story.append(Paragraph("Artículos vendidos", st["h"]))
    if rep["items"]:
        story.append(table([["Artículo", "Cantidad", "Total"]] +
                           [[i["name"] + (" (venta rápida)" if i["is_manual"] else ""),
                             money.format_quantity(i["qty_milli"], i["unit_label"]), c(i["total"])]
                            for i in rep["items"]], [W * .6, W * .2, W * .2], (1, 2), False, True))
    else:
        story.append(Paragraph("Sin ventas.", st["n"]))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(fn, 7.5)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(15 * mm, 10 * mm, config.FISCAL_NOTICE)
        canvas.drawRightString(195 * mm, 10 * mm, f"Página {doc.page}")
        canvas.restoreState()

    Path(path).parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm,
                      bottomMargin=18 * mm, title=title, author="LBM digital").build(story, onFirstPage=footer, onLaterPages=footer)
    return Path(path)


# ---------------- CSV ----------------
def sales_csv_bytes(conn, session_id):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow(["numero", "fecha_hora", "estado", "metodo_pago", "nombre_sinpe", "articulo", "cantidad",
                "unidad", "precio_unitario", "subtotal", "total_venta", "motivo_anulacion"])
    for r in conn.execute(
            "SELECT s.number,s.created_at,s.status,s.payment_method,s.sinpe_name,s.total,s.void_reason,"
            "i.name_snapshot,i.quantity_milli,i.unit_label_snapshot,i.unit_price,i.subtotal "
            "FROM sales s JOIN sale_items i ON i.sale_id=s.id WHERE s.session_id=? ORDER BY s.number,i.id",
            (session_id,)):
        w.writerow([r["number"], clock.format_local(r["created_at"]), r["status"], METHOD_LABELS[r["payment_method"]],
                    r["sinpe_name"] or "", r["name_snapshot"], money.format_quantity(r["quantity_milli"]),
                    r["unit_label_snapshot"] or "unidad", r["unit_price"], r["subtotal"], r["total"],
                    r["void_reason"] or ""])
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def save_report_files(conn, session_id):
    """Guarda PDF y CSV del informe en Documentos\\LBM digital\\Informes. Devuelve (pdf, csv)."""
    config.ensure_dirs()
    rep = get_report(conn, session_id)
    base = report_basename(rep)
    pdf = build_pdf(rep, config.reports_dir() / f"{base}.pdf")
    csvp = config.reports_dir() / f"{base}_ventas.csv"
    csvp.write_bytes(sales_csv_bytes(conn, session_id))
    return pdf, csvp


def list_closed_reports(conn, limit=100):
    out = []
    for r in conn.execute("SELECT id,opened_at,closed_at,opening_amount,expected_cash,counted_cash,difference,"
                          "report_snapshot FROM cash_sessions WHERE status='cerrada' ORDER BY id DESC LIMIT ?", (limit,)):
        snap = json.loads(r["report_snapshot"])
        out.append({"id": r["id"], "opened_at": r["opened_at"], "closed_at": r["closed_at"],
                    "expected_cash": r["expected_cash"], "counted_cash": r["counted_cash"],
                    "difference": r["difference"], "total_sales": snap["total_sales"],
                    "expenses_total": snap["expenses_total"]})
    return out
