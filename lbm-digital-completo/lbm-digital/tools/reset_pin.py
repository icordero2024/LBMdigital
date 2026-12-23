"""Restablece el PIN. Requiere acceso físico a la computadora.
Uso (desde la carpeta del programa):  python -m tools.reset_pin
Después, la aplicación pedirá crear un PIN nuevo. Queda registrado en auditoría."""
from app import config, db
from app.services import security


def main():
    print("LBM digital - Restablecer PIN")
    print("Esto borra el PIN actual; al abrir la aplicación se pedirá crear uno nuevo.")
    if input("Escriba RESTABLECER para continuar: ").strip() != "RESTABLECER":
        print("Cancelado. No se hizo ningún cambio.")
        return 1
    conn = db.open_database(config.db_path())
    security.admin_reset_pin(conn)
    print("Listo. El PIN fue restablecido.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
