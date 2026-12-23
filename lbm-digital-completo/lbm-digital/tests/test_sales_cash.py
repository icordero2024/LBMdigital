import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest

from app import clock, db
from app.errors import ConflictError, NotFoundError, ValidationError
from app.services import cash, drafts, expenses, products, reports, sales


def mkp(conn, name="Cuaderno", price=1500, stock=10000, **kw):
    return products.create_product(conn, name=name, price=price, stock_milli=stock, **kw)


def sell(conn, items, method="efectivo", **pay):
    """items: lista de (product_id|None, qty_milli, precio, nombre) -> venta."""
    d = drafts.create_draft(conn)
    for pid, q, price, name in items:
        if pid:
            drafts.add_product(conn, d, pid, q)
        else:
            drafts.add_manual(conn, d, name, q, price)
    return sales.finalize_sale(conn, d, method, **pay)


def next_day():
    clock.advance(86400)


# ---------- caja ----------
def test_open_cash_rules(conn):
    with pytest.raises(ValidationError):
        cash.open_cash(conn, -5)
    cash.open_cash(conn, 20000)
    with pytest.raises(ConflictError):
        cash.open_cash(conn, 1000)
    s = cash.get_open_session(conn)
    assert s["opening_amount"] == 20000 and s["status"] == "abierta"


def test_sale_requires_open_cash(conn):
    d = drafts.create_draft(conn)
    drafts.add_manual(conn, d, "x", 1000, 500)
    with pytest.raises(ValidationError) as e:
        sales.finalize_sale(conn, d, "tarjeta")
    assert e.value.code == "caja_cerrada"
    with pytest.raises(ValidationError):
        expenses.add_expense(conn, description="Luz", amount=100, payment_method="efectivo")


def test_spec_closing_example(conn):
    """Fondo 20 000 + ventas efectivo 75 000 - gastos efectivo 15 000 = 80 000; contado 79 500 => -500."""
    cash.open_cash(conn, 20000)
    for _ in range(3):
        sell(conn, [(None, 1000, 25000, "Mercadería")], "efectivo", cash_received=25000)
    sell(conn, [(None, 1000, 9000, "Otro")], "tarjeta")
    sell(conn, [(None, 1000, 6000, "Otro 2")], "sinpe", sinpe_name="Ana Mora")
    expenses.add_expense(conn, description="Agente", amount=15000, payment_method="efectivo")
    expenses.add_expense(conn, description="Internet", amount=8000, payment_method="tarjeta")
    sid = cash.close_cash(conn, 79500)
    s = conn.execute("SELECT * FROM cash_sessions WHERE id=?", (sid,)).fetchone()
    assert (s["expected_cash"], s["counted_cash"], s["difference"]) == (80000, 79500, -500)
    rep = reports.get_report(conn, sid)
    assert rep["sales_by_method"]["efectivo"] == {"total": 75000, "count": 3}
    assert rep["sales_by_method"]["tarjeta"]["total"] == 9000 and rep["sales_by_method"]["sinpe"]["total"] == 6000
    assert rep["total_sales"] == 90000 and rep["expenses_total"] == 23000 and rep["expenses_cash"] == 15000
    assert rep["economic_result"] == 67000            # distinto del efectivo esperado (80 000)
    assert rep["partial"] is False and rep["difference"] == -500
    # el cierre no se puede tocar
    with pytest.raises(Exception):
        with db.transaction(conn):
            conn.execute("UPDATE cash_sessions SET counted_cash=80000 WHERE id=?", (sid,))
    cash.open_cash(conn, 0)  # se puede abrir otra


def test_close_blocked_by_pending_draft_and_empty_drafts_removed(conn):
    cash.open_cash(conn, 1000)
    drafts.create_draft(conn)                       # vacío: se limpia solo
    d = drafts.create_draft(conn)
    drafts.add_manual(conn, d, "x", 1000, 500)
    with pytest.raises(ValidationError) as e:
        cash.close_cash(conn, 1000)
    assert e.value.code == "ventas_en_espera"
    drafts.delete_draft(conn, d)
    cash.close_cash(conn, 1000)


def test_manual_adjustment(conn):
    cash.open_cash(conn, 10000)
    cash.add_adjustment(conn, "entrada", 2000, "Cambio traído del banco")
    cash.add_adjustment(conn, "salida", 500, "Retiro")
    with pytest.raises(ValidationError):
        cash.add_adjustment(conn, "salida", 500, "")
    assert reports.session_summary(conn, cash.get_open_session(conn)["id"])["expected_cash"] == 11500


def test_stale_session_warning(conn):
    cash.open_cash(conn, 1000)
    assert cash.stale_session_warning(conn) is None
    clock.advance(86400 * 2)
    assert "sigue abierta" in cash.stale_session_warning(conn)


# ---------- ventas ----------
def test_registered_sale_discounts_stock_and_records_all(conn):
    cash.open_cash(conn, 0)
    p = mkp(conn, stock=5000)
    s = sell(conn, [(p["id"], 2000, 0, "")], "efectivo", cash_received=5000)
    assert s["number"] == 1 and s["total"] == 3000 and s["change_given"] == 2000
    assert products.get_product(conn, p["id"])["stock_milli"] == 3000
    assert s["items"][0]["unit_price"] == 1500 and s["items"][0]["name_snapshot"] == "Cuaderno"
    assert conn.execute("SELECT COUNT(*) FROM sale_drafts").fetchone()[0] == 0
    assert conn.execute("SELECT type,delta_milli FROM inventory_movements WHERE sale_id=?", (s["id"],)).fetchone()[0] == "venta"


def test_sale_with_zero_stock_is_never_blocked(conn):
    cash.open_cash(conn, 0)
    p = mkp(conn, stock=0)
    sell(conn, [(p["id"], 3000, 0, "")], "tarjeta")
    got = products.get_product(conn, p["id"])
    assert got["stock_milli"] == -3000 and got["stock_status"] == "negativo"
    d = drafts.create_draft(conn)
    drafts.add_product(conn, d, p["id"], 1000)
    assert drafts.get_draft(conn, d)["items"][0]["no_stock"] is True


def test_manual_sale_does_not_touch_inventory(conn):
    cash.open_cash(conn, 0)
    p = mkp(conn, stock=4000)
    s = sell(conn, [(None, 2000, 400, "Tela suelta")], "tarjeta")
    d = drafts.create_draft(conn)
    drafts.add_manual(conn, d, "Cinta", 2500, 400, "m")   # medida manual
    s2 = sales.finalize_sale(conn, d, "tarjeta")
    assert s2["items"][0]["subtotal"] == 1000 and s2["items"][0]["is_manual"] == 1
    assert products.get_product(conn, p["id"])["stock_milli"] == 4000
    assert conn.execute("SELECT COUNT(*) FROM inventory_movements WHERE type='venta'").fetchone()[0] == 0


def test_payment_validation(conn):
    cash.open_cash(conn, 0)
    d = drafts.create_draft(conn)
    drafts.add_manual(conn, d, "x", 1000, 3500)
    with pytest.raises(ValidationError) as e:
        sales.finalize_sale(conn, d, "efectivo", cash_received=3000)
    assert "₡500" in e.value.message
    with pytest.raises(ValidationError):
        sales.finalize_sale(conn, d, "efectivo")
    with pytest.raises(ValidationError):
        sales.finalize_sale(conn, d, "sinpe", sinpe_name="  ")
    with pytest.raises(ValidationError):
        sales.finalize_sale(conn, d, "cheque")
    assert conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 0     # nada se registró
    s = sales.finalize_sale(conn, d, "sinpe", sinpe_name="  Ana   Mora ")
    assert s["sinpe_name"] == "Ana Mora"
    with pytest.raises(NotFoundError) as e:                                   # doble clic
        sales.finalize_sale(conn, d, "sinpe", sinpe_name="Ana")
    assert e.value.code == "borrador_no_existe"
    d2 = drafts.create_draft(conn)
    with pytest.raises(ValidationError):
        sales.finalize_sale(conn, d2, "tarjeta")                              # vacía


def test_sale_is_all_or_nothing(conn, monkeypatch):
    cash.open_cash(conn, 0)
    a, b = mkp(conn, "A", stock=5000), mkp(conn, "B", stock=5000)
    d = drafts.create_draft(conn)
    drafts.add_product(conn, d, a["id"], 1000)
    drafts.add_product(conn, d, b["id"], 1000)
    real, calls = products.apply_stock_delta, []

    def flaky(*args, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("falla simulada")
        return real(*args, **kw)
    monkeypatch.setattr(products, "apply_stock_delta", flaky)
    with pytest.raises(RuntimeError):
        sales.finalize_sale(conn, d, "tarjeta")
    assert conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 0
    assert products.get_product(conn, a["id"])["stock_milli"] == 5000
    assert drafts.get_draft(conn, d)["count"] == 2                            # el carrito sigue intacto


def test_decimal_quantities_in_cart(conn):
    t = mkp(conn, "Tela", 1200, 20000, sell_mode="medida", unit_label="m")
    u = mkp(conn, "Lápiz", 300)
    d = drafts.create_draft(conn)
    drafts.add_product(conn, d, t["id"], 2500)
    drafts.add_product(conn, d, t["id"], 500)                                 # se une a la misma línea
    with pytest.raises(ValidationError):
        drafts.add_product(conn, d, u["id"], 1500)
    got = drafts.get_draft(conn, d)
    assert got["count"] == 1 and got["items"][0]["quantity_milli"] == 3000 and got["total"] == 3600
    drafts.set_item_quantity(conn, d, got["items"][0]["id"], 333)
    assert drafts.get_draft(conn, d)["total"] == 400                          # 0,333 × 1200 = 399,6 -> 400
    with pytest.raises(NotFoundError):
        drafts.remove_item(conn, d, 9999)


def test_inactive_product_in_draft_blocks_sale(conn):
    cash.open_cash(conn, 0)
    p = mkp(conn)
    d = drafts.create_draft(conn)
    drafts.add_product(conn, d, p["id"], 1000)
    products.set_active(conn, p["id"], False)
    with pytest.raises(ValidationError):
        sales.finalize_sale(conn, d, "tarjeta")
    with pytest.raises(ValidationError):
        drafts.add_product(conn, d, p["id"], 1000)


def test_history_search(conn):
    cash.open_cash(conn, 0)
    sell(conn, [(None, 1000, 1000, "uno")], "tarjeta")
    sell(conn, [(None, 1000, 2000, "dos")], "tarjeta")
    assert [s["number"] for s in sales.list_sales(conn, date=clock.today_local())] == [2, 1]
    assert sales.list_sales(conn, date="2020-01-01") == []
    assert sales.get_sale_by_number(conn, 2)["total"] == 2000
    with pytest.raises(NotFoundError):
        sales.get_sale_by_number(conn, 99)


# ---------- anulaciones ----------
def test_void_sale_in_current_session(conn):
    cash.open_cash(conn, 10000)
    p = mkp(conn, stock=5000)
    s = sell(conn, [(p["id"], 2000, 0, "")], "efectivo", cash_received=3000)
    sid = cash.get_open_session(conn)["id"]
    assert reports.session_summary(conn, sid)["expected_cash"] == 13000
    with pytest.raises(ValidationError):
        sales.void_sale(conn, s["id"], "")
    v = sales.void_sale(conn, s["id"], "Se cobró de más")
    assert v["status"] == "anulada" and products.get_product(conn, p["id"])["stock_milli"] == 5000
    rep = reports.session_summary(conn, sid)
    assert rep["expected_cash"] == 10000 and rep["total_sales"] == 0 and len(rep["voided_sales"]) == 1
    assert rep["movements"][0]["type"] == "devolucion_venta_actual" and rep["movements"][0]["affects_cash"] == 0
    with pytest.raises(ValidationError):
        sales.void_sale(conn, s["id"], "otra vez")
    assert conn.execute("SELECT COUNT(*) FROM sales WHERE number=1").fetchone()[0] == 1   # conserva el registro


def test_void_previous_day_cash_sale_creates_cash_movement(conn):
    cash.open_cash(conn, 20000)
    p = mkp(conn, stock=5000)
    s_cash = sell(conn, [(p["id"], 1000, 0, "")], "efectivo", cash_received=1500)
    s_card = sell(conn, [(p["id"], 1000, 0, "")], "tarjeta")
    s_sinpe = sell(conn, [(p["id"], 1000, 0, "")], "sinpe", sinpe_name="Luis Rojas")
    s1 = cash.close_cash(conn, 21500)
    snap_before = conn.execute("SELECT report_snapshot FROM cash_sessions WHERE id=?", (s1,)).fetchone()[0]
    next_day()
    with pytest.raises(ValidationError):                       # sin caja abierta no se puede anular
        sales.void_sale(conn, s_cash["id"], "Cliente devolvió")
    cash.open_cash(conn, 5000)
    s2 = cash.get_open_session(conn)["id"]
    sales.void_sale(conn, s_cash["id"], "Cliente devolvió")
    assert reports.session_summary(conn, s2)["expected_cash"] == 5000 - 1500
    sales.void_sale(conn, s_card["id"], "Error de cobro")
    sales.void_sale(conn, s_sinpe["id"], "Error de cobro")
    rep = reports.session_summary(conn, s2)
    assert rep["expected_cash"] == 3500                         # tarjeta y SINPE no mueven efectivo físico
    assert rep["refunds_prior_total"] == 4500 and len(rep["movements"]) == 3
    texts = " | ".join(m["reason"] for m in rep["movements"])
    assert "datáfono" in texts and "SINPE a Luis Rojas" in texts and "devolver el efectivo" in texts
    assert rep["net_result"] == 0 - 0 - 4500
    assert conn.execute("SELECT report_snapshot FROM cash_sessions WHERE id=?", (s1,)).fetchone()[0] == snap_before
    assert products.get_product(conn, p["id"])["stock_milli"] == 5000       # inventario recuperado
    cash.close_cash(conn, 3500)
    assert reports.get_report(conn, s1)["total_sales"] == 4500              # el informe viejo no cambió


# ---------- gastos ----------
def test_expenses(conn):
    cash.open_cash(conn, 0)
    for kw in ({"description": "", "amount": 100, "payment_method": "efectivo"},
               {"description": "Luz", "amount": 0, "payment_method": "efectivo"},
               {"description": "Luz", "amount": 100, "payment_method": "cheque"}):
        with pytest.raises(ValidationError):
            expenses.add_expense(conn, **kw)
    e1 = expenses.add_expense(conn, description="Luz", amount=5000, payment_method="otro", notes="Mes")
    expenses.add_expense(conn, description="Café", amount=1500, payment_method="efectivo")
    rows = expenses.list_expenses(conn, date_from=clock.today_local(), date_to=clock.today_local())
    assert [r["description"] for r in rows] == ["Café", "Luz"]
    sid = cash.get_open_session(conn)["id"]
    assert reports.session_summary(conn, sid)["expected_cash"] == -1500
    expenses.delete_expense(conn, e1)
    assert len(expenses.list_expenses(conn)) == 1
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='gasto_eliminado'").fetchone()[0] == 1


# ---------- persistencia del carrito ----------
def test_draft_survives_abrupt_process_death(conn, dbfile):
    code = (
        "import os,sys\n"
        f"sys.path.insert(0,{str(Path(__file__).resolve().parent.parent)!r})\n"
        "from app import db\nfrom app.services import drafts\n"
        f"c=db.open_database({str(dbfile)!r})\n"
        "d=drafts.create_draft(c)\n"
        "drafts.add_manual(c,d,'Libro',1000,4500)\n"
        "drafts.add_manual(c,d,'Regla',2000,800)\n"
        "os._exit(1)\n")                                   # muerte sin cerrar nada (corte de luz)
    assert subprocess.run([sys.executable, "-c", code]).returncode == 1
    got = drafts.list_drafts(conn, only_with_items=True)
    assert len(got) == 1 and got[0]["count"] == 2 and got[0]["total"] == 6100


def test_draft_cleanup(conn):
    old = drafts.create_draft(conn)
    drafts.add_manual(conn, old, "viejo", 1000, 100)
    clock.advance(86400 * 8)
    keep = drafts.create_draft(conn)
    drafts.add_manual(conn, keep, "nuevo", 1000, 100)
    drafts.create_draft(conn)
    assert drafts.cleanup(conn, keep_id=keep) == 2
    assert [d["id"] for d in drafts.list_drafts(conn)] == [keep]


# ---------- informes ----------
def test_pdf_and_csv(conn, tmp_path):
    cash.open_cash(conn, 20000)
    p = mkp(conn)
    sell(conn, [(p["id"], 1000, 0, "")], "efectivo", cash_received=2000)
    sell(conn, [(None, 2000, 400, "Tela suelta")], "sinpe", sinpe_name="Ana")
    expenses.add_expense(conn, description="Agente", amount=500, payment_method="efectivo")
    sid = cash.close_cash(conn, 21000)
    pdf, csvp = reports.save_report_files(conn, sid)
    data = pdf.read_bytes()
    assert data.startswith(b"%PDF") and len(data) > 3000
    text = csvp.read_bytes().decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert lines[0].startswith("numero;fecha_hora;estado") and len(lines) == 3
    assert "Ana" in text and "completada" in text and "Tela suelta" in text
    rep = reports.get_report(conn, sid)
    assert len(reports.list_closed_reports(conn)) == 1 and rep["items"][0]["name"] in ("Cuaderno", "Tela suelta")
    partial = reports.get_report(conn, cash.open_cash(conn, 0))
    assert partial["partial"] is True
    assert reports.build_pdf(partial, tmp_path / "p.pdf").exists()
