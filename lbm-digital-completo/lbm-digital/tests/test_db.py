import sqlite3

import pytest

from app import db
from tests.conftest import close_session, make_sale, open_session

BAD = sqlite3.DatabaseError


def test_migrations_idempotent(dbfile):
    c1 = db.open_database(dbfile)
    assert db.schema_version(c1) == 1
    c1.close()
    c2 = db.open_database(dbfile)
    assert db.schema_version(c2) == 1
    assert c2.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert c2.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c2.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert db.integrity_ok(c2)


def test_failed_migration_rolls_back(tmp_path):
    mdir = tmp_path / "m"
    mdir.mkdir()
    (mdir / "001_a.sql").write_text("CREATE TABLE a(x INTEGER);")
    (mdir / "002_b.sql").write_text("CREATE TABLE b(x INTEGER); INSERT INTO nope VALUES (1);")
    c = db.connect(tmp_path / "x.db")
    with pytest.raises(Exception):
        db.migrate(c, mdir)
    names = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
    assert "a" in names and "b" not in names
    assert db.schema_version(c) == 1


def test_transaction_rollback_and_nesting(conn):
    with pytest.raises(RuntimeError):
        with db.transaction(conn):
            conn.execute("INSERT INTO settings(key,value) VALUES('k1','v')")
            raise RuntimeError("boom")
    assert conn.execute("SELECT 1 FROM settings WHERE key='k1'").fetchone() is None
    with db.transaction(conn):
        conn.execute("INSERT INTO settings(key,value) VALUES('k2','v')")
        with pytest.raises(ValueError):
            with db.transaction(conn):
                conn.execute("INSERT INTO settings(key,value) VALUES('k3','v')")
                raise ValueError
    assert conn.execute("SELECT 1 FROM settings WHERE key='k2'").fetchone()
    assert conn.execute("SELECT 1 FROM settings WHERE key='k3'").fetchone() is None


def test_only_one_open_session(conn):
    open_session(conn)
    with pytest.raises(BAD):
        open_session(conn)


def test_closed_session_is_immutable(conn):
    sid = open_session(conn)
    close_session(conn, sid)
    for sql in ("UPDATE cash_sessions SET counted_cash=1 WHERE id=?",
                "UPDATE cash_sessions SET report_snapshot='x' WHERE id=?",
                "DELETE FROM cash_sessions WHERE id=?"):
        with pytest.raises(BAD):
            with db.transaction(conn):
                conn.execute(sql, (sid,))
    assert conn.execute("SELECT counted_cash FROM cash_sessions").fetchone()[0] == 20000
    open_session(conn)  # tras cerrar se puede abrir otra


def test_close_requires_all_fields(conn):
    sid = open_session(conn)
    with pytest.raises(BAD):
        with db.transaction(conn):
            conn.execute("UPDATE cash_sessions SET status='cerrada' WHERE id=?", (sid,))


@pytest.fixture
def product(conn):
    from app.services import products
    return products.create_product(conn, name="Cuaderno", price=1000, stock_milli=5000)["id"]


def test_sale_needs_open_session(conn, product):
    sid = open_session(conn)
    close_session(conn, sid)
    with pytest.raises(BAD):
        make_sale(conn, sid, product)


def test_sale_rules(conn, product):
    sid = open_session(conn)
    sale = make_sale(conn, sid, product)
    # no se puede cambiar el total, ni borrar
    for sql in ("UPDATE sales SET total=1 WHERE id=?", "DELETE FROM sales WHERE id=?",
                "UPDATE sale_items SET quantity_milli=2000 WHERE sale_id=?",
                "DELETE FROM sale_items WHERE sale_id=?"):
        with pytest.raises(BAD):
            with db.transaction(conn):
                conn.execute(sql, (sale,))
    # anular exige motivo y sesión abierta
    with pytest.raises(BAD):
        with db.transaction(conn):
            conn.execute("UPDATE sales SET status='anulada' WHERE id=?", (sale,))
    with db.transaction(conn):
        conn.execute("UPDATE sales SET status='anulada', voided_at=?, void_reason='error', "
                     "voided_in_session_id=? WHERE id=?", ("2026-12-17T13:00:00Z", sid, sale))
    # una anulada no vuelve a completada
    with pytest.raises(BAD):
        with db.transaction(conn):
            conn.execute("UPDATE sales SET status='completada' WHERE id=?", (sale,))


def test_void_must_be_recorded_in_open_session(conn, product):
    s1 = open_session(conn)
    sale = make_sale(conn, s1, product)
    close_session(conn, s1)
    with pytest.raises(BAD):  # anular apuntando a la sesión cerrada
        with db.transaction(conn):
            conn.execute("UPDATE sales SET status='anulada', voided_at='2026-12-18T00:00:00Z', "
                         "void_reason='x', voided_in_session_id=? WHERE id=?", (s1, sale))
    s2 = open_session(conn)
    with db.transaction(conn):  # venta vieja anulada en la sesión nueva: permitido
        conn.execute("UPDATE sales SET status='anulada', voided_at='2026-12-18T00:00:00Z', "
                     "void_reason='x', voided_in_session_id=? WHERE id=?", (s2, sale))
    assert conn.execute("SELECT status FROM sales").fetchone()[0] == "anulada"
    assert conn.execute("SELECT counted_cash FROM cash_sessions WHERE id=?", (s1,)).fetchone()[0] == 20000


def test_sale_check_constraints(conn, product):
    sid = open_session(conn)
    base = ("INSERT INTO sales(number,session_id,created_at,total,payment_method,cash_received,"
            "change_given,sinpe_name) VALUES (?,?,'2026-12-17T12:00:00Z',?,?,?,?,?)")
    with pytest.raises(BAD):   # efectivo insuficiente
        with db.transaction(conn):
            conn.execute(base, (1, sid, 3500, "efectivo", 3000, 0, None))
    with pytest.raises(BAD):   # vuelto mal calculado
        with db.transaction(conn):
            conn.execute(base, (1, sid, 3500, "efectivo", 5000, 1000, None))
    with pytest.raises(BAD):   # sinpe sin nombre
        with db.transaction(conn):
            conn.execute(base, (1, sid, 3500, "sinpe", None, None, "  "))
    with db.transaction(conn):  # tarjeta correcta
        conn.execute(base, (1, sid, 3500, "tarjeta", None, None, None))
    with pytest.raises(BAD):   # número repetido
        with db.transaction(conn):
            conn.execute(base, (1, sid, 100, "tarjeta", None, None, None))


def test_sale_item_constraints(conn, product):
    sid = open_session(conn)
    with db.transaction(conn):
        sale = conn.execute("INSERT INTO sales(number,session_id,created_at,total,payment_method) "
                            "VALUES (1,?,'2026-12-17T12:00:00Z',1000,'tarjeta')", (sid,)).lastrowid
    ins = ("INSERT INTO sale_items(sale_id,product_id,name_snapshot,quantity_milli,unit_label_snapshot,"
           "unit_price,subtotal,is_manual) VALUES (?,?,?,?,?,?,?,?)")
    with pytest.raises(BAD):   # subtotal incorrecto
        with db.transaction(conn):
            conn.execute(ins, (sale, product, "x", 1000, None, 1000, 999, 0))
    with pytest.raises(BAD):   # decimales sin unidad de medida
        with db.transaction(conn):
            conn.execute(ins, (sale, product, "x", 1500, None, 1000, 1500, 0))
    with pytest.raises(BAD):   # manual con product_id
        with db.transaction(conn):
            conn.execute(ins, (sale, product, "x", 1000, None, 1000, 1000, 1))
    with db.transaction(conn):  # manual correcto, con decimales y unidad
        conn.execute(ins, (sale, None, "Tela", 2500, "m", 400, 1000, 1))


def test_cash_movements_and_audit_are_protected(conn, product):
    mv = ("INSERT INTO cash_movements(session_id,type,amount,affects_cash,related_sale_id,reason,created_at) "
          "VALUES (?,?,?,?,?,?,'2026-12-17T12:00:00Z')")
    sid = open_session(conn)
    sale = make_sale(conn, sid, product)
    close_session(conn, sid)
    with pytest.raises(BAD):   # sesión cerrada
        with db.transaction(conn):
            conn.execute(mv, (sid, "ajuste_manual_entrada", 100, 1, None, "x"))
    s2 = open_session(conn)
    with pytest.raises(BAD):   # ajuste manual debe afectar el efectivo
        with db.transaction(conn):
            conn.execute(mv, (s2, "ajuste_manual_entrada", 100, 0, None, "x"))
    with pytest.raises(BAD):   # devolución sin venta relacionada
        with db.transaction(conn):
            conn.execute(mv, (s2, "devolucion_venta_anterior", 100, 1, None, "x"))
    with db.transaction(conn):
        conn.execute(mv, (s2, "devolucion_venta_anterior", 1000, 1, sale, "Cliente devolvió"))
        conn.execute(mv, (s2, "devolucion_venta_anterior", 1000, 0, sale, "Reembolsar por datáfono"))
    for sql in ("UPDATE cash_movements SET amount=1", "DELETE FROM cash_movements"):
        with pytest.raises(BAD):
            with db.transaction(conn):
                conn.execute(sql)
    with db.transaction(conn):
        conn.execute("INSERT INTO audit_log(at,action) VALUES ('2026-12-17T12:00:00Z','test')")
    for sql in ("UPDATE audit_log SET action='x'", "DELETE FROM audit_log"):
        with pytest.raises(BAD):
            with db.transaction(conn):
                conn.execute(sql)


def test_expenses_follow_session_state(conn):
    sid = open_session(conn)
    ins = ("INSERT INTO expenses(session_id,description,amount,payment_method,created_at) "
           "VALUES (?,?,?,?,'2026-12-17T12:00:00Z')")
    with db.transaction(conn):
        eid = conn.execute(ins, (sid, "Luz", 5000, "efectivo")).lastrowid
        conn.execute("UPDATE expenses SET amount=6000 WHERE id=?", (eid,))
    with pytest.raises(BAD):
        with db.transaction(conn):
            conn.execute(ins, (sid, "Agua", 0, "efectivo"))
    close_session(conn, sid)
    for sql, args in ((ins, (sid, "Tarde", 1, "otro")),
                      ("UPDATE expenses SET amount=1 WHERE id=?", (eid,)),
                      ("DELETE FROM expenses WHERE id=?", (eid,))):
        with pytest.raises(BAD):
            with db.transaction(conn):
                conn.execute(sql, args)
