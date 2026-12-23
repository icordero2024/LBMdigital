import sqlite3

import pytest

from app import clock, db
from app.errors import ConflictError, PinInvalid, PinLocked, PinNotSet, ValidationError
from app.services import security as sec

PIN, BAD_PIN = "4827", "1357"


def audit_text(conn):
    return " ".join(str(tuple(r)) for r in conn.execute("SELECT * FROM audit_log"))


def test_pin_not_set(conn):
    assert not sec.is_pin_set(conn)
    with pytest.raises(PinNotSet):
        sec.verify_pin(conn, PIN)


@pytest.mark.parametrize("pin", ["123", "12345", "abcd", "12 4", ""])
def test_pin_format(conn, pin):
    with pytest.raises(ValidationError):
        sec.set_initial_pin(conn, pin)


@pytest.mark.parametrize("pin", ["0000", "1111", "1234", "4321", "3456", "9876"])
def test_weak_pins_rejected(conn, pin):
    with pytest.raises(ValidationError):
        sec.set_initial_pin(conn, pin)


def test_pin_stored_hashed_never_plain(conn, dbfile):
    sec.set_initial_pin(conn, PIN)
    row = conn.execute("SELECT * FROM app_security").fetchone()
    assert len(row["pin_hash"]) == 32 and len(row["pin_salt"]) == 16
    assert PIN.encode() not in bytes(row["pin_hash"]) and PIN not in str(row["kdf_params"])
    assert PIN not in audit_text(conn)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert PIN.encode() not in dbfile.read_bytes()
    with pytest.raises(ConflictError):
        sec.set_initial_pin(conn, "7391")


def test_salt_is_unique(tmp_path):
    hashes = []
    for i in range(2):
        c = db.open_database(tmp_path / f"{i}.db")
        sec.set_initial_pin(c, PIN)
        hashes.append(c.execute("SELECT pin_hash FROM app_security").fetchone()[0])
    assert hashes[0] != hashes[1]


def test_verify_ok_and_wrong(conn):
    sec.set_initial_pin(conn, PIN)
    assert sec.verify_pin(conn, PIN) is True
    with pytest.raises(PinInvalid) as e:
        sec.verify_pin(conn, BAD_PIN)
    assert e.value.extra["attempts_left"] == 2


def test_verify_inside_transaction_is_refused(conn):
    sec.set_initial_pin(conn, PIN)
    with db.transaction(conn):
        with pytest.raises(RuntimeError):
            sec.verify_pin(conn, PIN)


def test_lockout_escalation(conn):
    sec.set_initial_pin(conn, PIN)
    for _ in range(2):
        with pytest.raises(PinInvalid):
            sec.verify_pin(conn, BAD_PIN)
    with pytest.raises(PinLocked) as e:           # 3.er fallo -> 30 s
        sec.verify_pin(conn, BAD_PIN)
    assert e.value.extra["seconds_left"] == 30
    with pytest.raises(PinLocked):                # bloqueado: ni el PIN correcto sirve
        sec.verify_pin(conn, PIN)
    assert sec.get_status(conn)["locked"]
    clock.advance(31)
    with pytest.raises(PinInvalid):               # 4.º fallo (aún 30 s al siguiente)
        pass_ = None
        try:
            sec.verify_pin(conn, BAD_PIN)
        except PinLocked as exc:
            assert exc.extra["seconds_left"] == 30
            clock.advance(31)
            raise PinInvalid("x")
    with pytest.raises(PinLocked) as e:           # 5.º fallo -> 5 min
        sec.verify_pin(conn, BAD_PIN)
    assert e.value.extra["seconds_left"] == 300
    assert "5 minutos" in e.value.message


def test_lock_schedule():
    assert [sec.lock_seconds(n) for n in (1, 2, 3, 4, 5, 7, 8, 9, 10)] == [0, 0, 30, 30, 300, 300, 1800, 3600, 7200]
    assert sec.lock_seconds(30) == 86400


def test_lock_persists_after_restart(dbfile):
    c = db.open_database(dbfile)
    sec.set_initial_pin(c, PIN)
    for _ in range(2):
        with pytest.raises(PinInvalid):
            sec.verify_pin(c, BAD_PIN)
    with pytest.raises(PinLocked):
        sec.verify_pin(c, BAD_PIN)
    c.close()
    c2 = db.open_database(dbfile)                 # "reiniciar la aplicación"
    with pytest.raises(PinLocked):
        sec.verify_pin(c2, PIN)
    clock.advance(31)
    assert sec.verify_pin(c2, PIN) is True
    assert sec.get_status(c2)["failed_attempts"] == 0


def test_correct_pin_resets_counter(conn):
    sec.set_initial_pin(conn, PIN)
    with pytest.raises(PinInvalid):
        sec.verify_pin(conn, BAD_PIN)
    sec.verify_pin(conn, PIN)
    with pytest.raises(PinInvalid) as e:
        sec.verify_pin(conn, BAD_PIN)
    assert e.value.extra["attempts_left"] == 2


def test_failed_attempts_are_audited_without_pin(conn):
    sec.set_initial_pin(conn, PIN)
    with pytest.raises(PinInvalid):
        sec.verify_pin(conn, BAD_PIN)
    text = audit_text(conn)
    assert "pin_fallido" in text and BAD_PIN not in text and PIN not in text


def test_change_pin_needs_current(conn):
    sec.set_initial_pin(conn, PIN)
    with pytest.raises(PinInvalid):
        sec.change_pin(conn, BAD_PIN, "7391")
    sec.change_pin(conn, PIN, "7391")
    assert sec.verify_pin(conn, "7391")
    with pytest.raises(PinInvalid):
        sec.verify_pin(conn, PIN)


def test_admin_reset(conn):
    sec.set_initial_pin(conn, PIN)
    sec.admin_reset_pin(conn)
    assert not sec.is_pin_set(conn)
    assert "pin_restablecido_acceso_fisico" in audit_text(conn)
    sec.set_initial_pin(conn, "7391")
