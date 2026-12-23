"""Registro de auditoría (solo se agrega, nunca se edita). Usar dentro de la transacción de la operación."""
import json

from .. import clock


def log(conn, action, entity=None, entity_id=None, details=None):
    conn.execute(
        "INSERT INTO audit_log(at, action, entity, entity_id, details) VALUES (?,?,?,?,?)",
        (clock.now_iso(), action, entity, entity_id,
         json.dumps(details, ensure_ascii=False) if details is not None else None),
    )
