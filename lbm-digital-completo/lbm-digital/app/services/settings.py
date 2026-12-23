"""Configuración no sensible. Nunca guarda contraseñas ni PIN."""
from ..db import transaction
from ..errors import ValidationError

DEFAULTS = {"low_stock_default_milli": "3000"}
_FORBIDDEN = ("pass", "pin", "secret", "clave", "token")


def get(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row:
        return row["value"]
    return DEFAULTS.get(key, default)


def get_int(conn, key, default=0):
    try:
        return int(get(conn, key, default))
    except (TypeError, ValueError):
        return default


def set_value(conn, key, value):
    if any(w in key.lower() for w in _FORBIDDEN):
        raise ValidationError("Las contraseñas no se guardan en la configuración.")
    with transaction(conn):
        conn.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
