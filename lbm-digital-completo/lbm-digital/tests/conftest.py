import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import clock, db  # noqa: E402


@pytest.fixture(autouse=True)
def fake_clock():
    clock.set_fake_now(datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc))
    yield
    clock.set_fake_now(None)


@pytest.fixture(autouse=True)
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("LBM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LBM_DOCS_DIR", str(tmp_path / "docs"))


@pytest.fixture
def dbfile(tmp_path):
    return tmp_path / "lbm.db"


@pytest.fixture
def conn(dbfile):
    c = db.open_database(dbfile)
    yield c
    c.close()


# ---- ayudas de SQL crudo para probar triggers ----
def open_session(conn, amount=20000):
    with db.transaction(conn):
        return conn.execute("INSERT INTO cash_sessions(opened_at,opening_amount) VALUES (?,?)",
                            (clock.now_iso(), amount)).lastrowid


def close_session(conn, sid):
    with db.transaction(conn):
        conn.execute("UPDATE cash_sessions SET status='cerrada', closed_at=?, expected_cash=20000, "
                     "counted_cash=20000, difference=0, report_snapshot='{}' WHERE id=?",
                     (clock.now_iso(), sid))


def make_sale(conn, session_id, product_id, qty_milli=1000, price=1000, number=1):
    total = (price * qty_milli + 500) // 1000
    with db.transaction(conn):
        sid = conn.execute(
            "INSERT INTO sales(number,session_id,created_at,total,payment_method,cash_received,change_given) "
            "VALUES (?,?,?,?,?,?,?)",
            (number, session_id, clock.now_iso(), total, "efectivo", total, 0)).lastrowid
        conn.execute(
            "INSERT INTO sale_items(sale_id,product_id,name_snapshot,quantity_milli,unit_label_snapshot,"
            "unit_price,subtotal,is_manual) VALUES (?,?,?,?,?,?,?,0)",
            (sid, product_id, "x", qty_milli, None, price, total))
    return sid
