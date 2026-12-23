"""PIN: hash scrypt con sal, comparación en tiempo constante y bloqueo escalonado persistente."""
import hashlib
import hmac
import json
import math
import os
import re
from datetime import timedelta

from .. import clock
from ..db import transaction
from ..errors import ConflictError, PinInvalid, PinLocked, PinNotSet, ValidationError
from . import audit

PIN_LENGTH = 4
KDF = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 32, "maxmem": 64 * 1024 * 1024}
LOCK_THRESHOLDS = (3, 5, 8)
MAX_LOCK_SECONDS = 24 * 3600


def lock_seconds(failed):
    if failed < 3:
        return 0
    if failed < 5:
        return 30
    if failed < 8:
        return 300
    return min(1800 * 2 ** (failed - 8), MAX_LOCK_SECONDS)


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def human_wait(seconds):
    seconds = max(1, int(seconds))
    if seconds < 60:
        return _plural(seconds, "segundo", "segundos")
    if seconds < 3600:
        return _plural(math.ceil(seconds / 60), "minuto", "minutos")
    return _plural(math.ceil(seconds / 3600), "hora", "horas")


def _derive(pin, salt, params):
    return hashlib.scrypt(pin.encode("utf-8"), salt=salt, n=params["n"], r=params["r"],
                          p=params["p"], dklen=params["dklen"], maxmem=params["maxmem"])


def _check_format(pin):
    if not isinstance(pin, str) or not re.fullmatch(rf"\d{{{PIN_LENGTH}}}", pin):
        raise ValidationError(f"El PIN debe tener exactamente {PIN_LENGTH} números.")


def _check_not_weak(pin):
    digits = [int(c) for c in pin]
    diffs = {b - a for a, b in zip(digits, digits[1:])}
    if len(set(digits)) == 1 or diffs == {1} or diffs == {-1}:
        raise ValidationError("Ese PIN es muy fácil de adivinar. Elija otro (evite 1234, 0000, etc.).")


def _store_pin(conn, pin, action):
    _check_format(pin)
    _check_not_weak(pin)
    salt = os.urandom(16)
    with transaction(conn):
        conn.execute(
            "UPDATE app_security SET pin_hash=?, pin_salt=?, kdf_params=?, failed_attempts=0, "
            "locked_until=NULL, last_failed_at=NULL, updated_at=? WHERE id=1",
            (_derive(pin, salt, KDF), salt, json.dumps(KDF), clock.now_iso()))
        audit.log(conn, action, "app_security", 1)


def is_pin_set(conn):
    return conn.execute("SELECT pin_hash FROM app_security WHERE id=1").fetchone()["pin_hash"] is not None


def get_status(conn):
    row = conn.execute("SELECT * FROM app_security WHERE id=1").fetchone()
    left = 0
    if row["locked_until"]:
        left = max(0, int((clock.parse_iso(row["locked_until"]) - clock.now_utc()).total_seconds()))
    return {"pin_set": row["pin_hash"] is not None, "locked": left > 0, "seconds_left": left,
            "failed_attempts": row["failed_attempts"]}


def set_initial_pin(conn, pin):
    if is_pin_set(conn):
        raise ConflictError("Ya existe un PIN. Para cambiarlo use «Cambiar PIN».")
    _store_pin(conn, pin, "pin_creado")


def verify_pin(conn, pin):
    """Devuelve True o lanza PinNotSet / PinInvalid / PinLocked.

    Debe llamarse FUERA de una transacción: el intento fallido se confirma
    de inmediato y no puede deshacerse por un rollback posterior.
    """
    if conn.in_transaction:
        raise RuntimeError("verify_pin debe llamarse antes de abrir la transacción de la operación.")
    _check_format(pin)
    outcome = None
    with transaction(conn):
        row = conn.execute("SELECT * FROM app_security WHERE id=1").fetchone()
        now = clock.now_utc()
        if row["pin_hash"] is None:
            outcome = ("notset",)
        elif row["locked_until"] and clock.parse_iso(row["locked_until"]) > now:
            outcome = ("locked", (clock.parse_iso(row["locked_until"]) - now).total_seconds(), False)
        else:
            candidate = _derive(pin, row["pin_salt"], json.loads(row["kdf_params"]))
            if hmac.compare_digest(candidate, row["pin_hash"]):
                if row["failed_attempts"] or row["locked_until"]:
                    conn.execute("UPDATE app_security SET failed_attempts=0, locked_until=NULL, "
                                 "last_failed_at=NULL WHERE id=1")
                    audit.log(conn, "pin_correcto_tras_fallos", "app_security", 1,
                              {"intentos_fallidos_previos": row["failed_attempts"]})
                outcome = ("ok",)
            else:
                failed = row["failed_attempts"] + 1
                secs = lock_seconds(failed)
                until = clock.to_iso(now + timedelta(seconds=secs)) if secs else None
                conn.execute("UPDATE app_security SET failed_attempts=?, locked_until=?, "
                             "last_failed_at=? WHERE id=1", (failed, until, clock.to_iso(now)))
                audit.log(conn, "pin_fallido", "app_security", 1,
                          {"intentos": failed, "bloqueo_segundos": secs})
                outcome = ("bad", failed, secs)
    kind = outcome[0]
    if kind == "ok":
        return True
    if kind == "notset":
        raise PinNotSet("Todavía no se ha creado un PIN. Créelo primero.")
    if kind == "locked":
        raise PinLocked(f"Demasiados intentos fallidos. Espere {human_wait(outcome[1])}.",
                        seconds_left=int(outcome[1]))
    _, failed, secs = outcome
    if secs:
        raise PinLocked(f"PIN incorrecto. Demasiados intentos: espere {human_wait(secs)}.",
                        seconds_left=secs)
    left = min(t for t in LOCK_THRESHOLDS if t > failed) - failed
    raise PinInvalid(f"PIN incorrecto. Le {'queda' if left == 1 else 'quedan'} "
                     f"{_plural(left, 'intento', 'intentos')} antes de un bloqueo temporal.",
                     attempts_left=left)


def change_pin(conn, current_pin, new_pin):
    verify_pin(conn, current_pin)
    _store_pin(conn, new_pin, "pin_cambiado")


def admin_reset_pin(conn):
    """Solo para tools/reset_pin.py (requiere acceso físico al equipo)."""
    with transaction(conn):
        conn.execute("UPDATE app_security SET pin_hash=NULL, pin_salt=NULL, kdf_params=NULL, "
                     "failed_attempts=0, locked_until=NULL, last_failed_at=NULL, updated_at=? WHERE id=1",
                     (clock.now_iso(),))
        audit.log(conn, "pin_restablecido_acceso_fisico", "app_security", 1)
