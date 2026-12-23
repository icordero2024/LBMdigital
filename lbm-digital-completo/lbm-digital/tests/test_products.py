import pytest

from app import db
from app.errors import ConflictError, NotFoundError, ValidationError
from app.services import products as p
from tests.conftest import make_sale, open_session


def mk(conn, **kw):
    kw.setdefault("name", "Cuaderno")
    kw.setdefault("price", 1500)
    return p.create_product(conn, **kw)


def test_create_and_defaults(conn):
    prod = mk(conn, stock_milli=10000)
    assert prod["stock_display"] == "10" and prod["price_display"] == "₡1\u00a0500"
    assert prod["min_stock_milli"] == 3000 and prod["barcode"] is None and prod["active"] == 1
    mv = conn.execute("SELECT type,delta_milli FROM inventory_movements").fetchall()
    assert [(m[0], m[1]) for m in mv] == [("inicial", 10000)]


def test_barcode_optional_many_without(conn):
    mk(conn, name="A")
    mk(conn, name="B", barcode="")
    mk(conn, name="C", barcode="   ")
    assert conn.execute("SELECT COUNT(*) FROM products WHERE barcode IS NULL").fetchone()[0] == 3


def test_duplicate_barcode_rejected(conn):
    mk(conn, name="A", barcode="7501")
    with pytest.raises(ConflictError) as e:
        mk(conn, name="B", barcode=" 7501 ")
    assert "«A»" in e.value.message and e.value.code == "codigo_duplicado"
    b = mk(conn, name="B", barcode="7502")
    with pytest.raises(ConflictError):
        p.update_product(conn, b["id"], barcode="7501")
    p.update_product(conn, b["id"], barcode="7502")   # mismo código propio: sin conflicto


def test_duplicate_barcode_with_inactive_product(conn):
    a = mk(conn, name="A", barcode="7501")
    p.set_active(conn, a["id"], False)
    with pytest.raises(ConflictError) as e:
        mk(conn, name="B", barcode="7501")
    assert "desactivado" in e.value.message


def test_duplicate_name_warning_and_override(conn):
    mk(conn, name="Lápiz Mongol")
    with pytest.raises(ConflictError) as e:
        mk(conn, name="  lapiz   mongol ")
    assert e.value.code == "nombre_duplicado"
    assert mk(conn, name="lapiz mongol", allow_duplicate_name=True)["id"]


@pytest.mark.parametrize("kw", [
    {"name": ""}, {"name": "x" * 121}, {"price": 0}, {"price": -5}, {"price": 10.5},
    {"barcode": "12 34"}, {"sell_mode": "otro"}, {"sell_mode": "medida"},
    {"stock_milli": 1500},                       # unidad con decimales
    {"min_stock_milli": -1},
])
def test_create_validation(conn, kw):
    with pytest.raises(ValidationError):
        mk(conn, **kw)


def test_measure_product(conn):
    t = mk(conn, name="Tela", price=1200, sell_mode="medida", unit_label="m", stock_milli=12500)
    assert t["stock_display"] == "12,5 m"
    p.adjust_stock(conn, t["id"], new_stock_milli=12250)
    assert p.get_product(conn, t["id"])["stock_display"] == "12,25 m"


def test_update_and_audit(conn):
    a = mk(conn, name="A", price=1000)
    out = p.update_product(conn, a["id"], name="Cuaderno grande", price=1800)
    assert out["price"] == 1800 and out["name"] == "Cuaderno grande"
    log = conn.execute("SELECT details FROM audit_log WHERE action='producto_editado'").fetchone()[0]
    assert "1800" in log
    n = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    p.update_product(conn, a["id"], price=1800)             # sin cambios: no audita
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == n
    with pytest.raises(TypeError):
        p.update_product(conn, a["id"], stock_milli=5)      # existencias solo por adjust_stock
    with pytest.raises(NotFoundError):
        p.update_product(conn, 999, price=5)


def test_sell_mode_change_rules(conn):
    t = mk(conn, name="Tela", sell_mode="medida", unit_label="m", stock_milli=2500)
    with pytest.raises(ValidationError):
        p.update_product(conn, t["id"], sell_mode="unidad")
    p.adjust_stock(conn, t["id"], new_stock_milli=3000)
    assert p.update_product(conn, t["id"], sell_mode="unidad")["unit_label"] is None
    with pytest.raises(ValidationError):
        p.update_product(conn, t["id"], sell_mode="medida")  # falta la unidad


def test_stock_can_go_negative_and_is_flagged(conn):
    a = mk(conn, stock_milli=1000)
    with db.transaction(conn):
        p.apply_stock_delta(conn, a["id"], -3000, "venta", note="prueba")
    got = p.get_product(conn, a["id"])
    assert got["stock_milli"] == -2000 and got["stock_status"] == "negativo"
    assert got["stock_display"] == "-2"
    with pytest.raises(RuntimeError):
        p.apply_stock_delta(conn, a["id"], 1000, "ajuste")   # fuera de transacción
    with db.transaction(conn):
        with pytest.raises(ValidationError):
            p.apply_stock_delta(conn, a["id"], 500, "ajuste")  # fracción en artículo por unidad


def test_stock_status_and_alerts(conn):
    ok = mk(conn, name="ok", stock_milli=10000)
    low = mk(conn, name="poco", stock_milli=2000)
    zero = mk(conn, name="cero", stock_milli=0)
    neg = mk(conn, name="neg", stock_milli=-1000)
    assert [x["stock_status"] for x in (ok, low, zero, neg)] == ["ok", "poco", "agotado", "negativo"]
    al = p.stock_alerts(conn)
    assert [x["name"] for x in al["poco"]] == ["poco"]
    assert [x["name"] for x in al["agotados"]] == ["cero"]
    assert [x["name"] for x in al["negativos"]] == ["neg"]
    assert p.inventory_summary(conn) == {"total": 4, "poco": 1, "agotados": 1, "negativos": 1}
    assert [x["name"] for x in p.list_products(conn, status="negativo")] == ["neg"]


def test_adjust_stock_records_movement(conn):
    a = mk(conn, stock_milli=5000)
    p.adjust_stock(conn, a["id"], new_stock_milli=4000, note="Conteo")
    rows = conn.execute("SELECT type,delta_milli,note FROM inventory_movements ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("inicial", 5000, "Existencia inicial"), ("ajuste", -1000, "Conteo")]
    with pytest.raises(ValidationError):
        p.adjust_stock(conn, a["id"], new_stock_milli=1500)


def test_search_by_name_accents_and_words(conn):
    mk(conn, name="Lápiz Mongol #2")
    mk(conn, name="Cuaderno rayado 100 hojas")
    mk(conn, name="Borrador 100%")
    assert [x["name"] for x in p.search_products(conn, "lapiz")] == ["Lápiz Mongol #2"]
    assert [x["name"] for x in p.search_products(conn, "LAPIZ mon")] == ["Lápiz Mongol #2"]
    assert [x["name"] for x in p.search_products(conn, "hojas cuaderno")] == ["Cuaderno rayado 100 hojas"]
    assert [x["name"] for x in p.search_products(conn, "100%")] == ["Borrador 100%"]  # % no es comodín
    assert p.search_products(conn, "zzz") == [] and p.search_products(conn, "  ") == []


def test_search_and_lookup_by_barcode(conn):
    a = mk(conn, name="A", barcode="7501234567890")
    mk(conn, name="B", barcode="7501999")
    assert p.find_by_barcode(conn, " 7501234567890\n")["id"] == a["id"]
    assert p.find_by_barcode(conn, "000") is None and p.find_by_barcode(conn, "") is None
    assert p.search_products(conn, "7501234567890")[0]["id"] == a["id"]
    assert len(p.search_products(conn, "7501")) == 2
    p.set_active(conn, a["id"], False)
    assert p.find_by_barcode(conn, "7501234567890") is None
    assert p.find_by_barcode(conn, "7501234567890", include_inactive=True)["id"] == a["id"]
    assert p.search_products(conn, "A")  == [] or all(x["active"] for x in p.search_products(conn, "A"))


def test_remove_never_sold_is_deleted_with_trace(conn):
    a = mk(conn, name="Borrable", stock_milli=4000, barcode="999")
    res = p.remove_product(conn, a["id"])
    assert res["action"] == "eliminado"
    assert conn.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM inventory_movements").fetchone()[0] == 0
    details = conn.execute("SELECT details FROM audit_log WHERE action='producto_eliminado'").fetchone()[0]
    assert "Borrable" in details and "999" in details
    mk(conn, name="Nuevo", barcode="999")            # el código queda libre


def test_remove_sold_product_is_only_deactivated(conn):
    a = mk(conn, name="Vendido", stock_milli=4000)
    sid = open_session(conn)
    make_sale(conn, sid, a["id"])
    res = p.remove_product(conn, a["id"])
    assert res["action"] == "desactivado" and "ventas" in res["reason"]
    row = p.get_product(conn, a["id"])
    assert row["active"] == 0
    assert conn.execute("SELECT COUNT(*) FROM sale_items").fetchone()[0] == 1
    assert p.list_products(conn) == [] and len(p.list_products(conn, include_inactive=True)) == 1
    assert p.set_active(conn, a["id"], True)["active"] == 1


def test_remove_product_in_draft_is_deactivated(conn):
    a = mk(conn, name="EnEspera")
    with db.transaction(conn):
        d = conn.execute("INSERT INTO sale_drafts(created_at,updated_at) VALUES ('x','x')").lastrowid
        conn.execute("INSERT INTO sale_draft_items(draft_id,product_id,name_snapshot,quantity_milli,unit_price)"
                     " VALUES (?,?,?,?,?)", (d, a["id"], "EnEspera", 1000, 1500))
    assert p.remove_product(conn, a["id"])["action"] == "desactivado"


def test_reactivate_blocked_if_barcode_taken_meanwhile(conn):
    a = mk(conn, name="A", barcode="123")
    p.set_active(conn, a["id"], False)
    # no se puede crear otro con el mismo código (el código sigue reservado)
    with pytest.raises(ConflictError):
        mk(conn, name="B", barcode="123")
