"""Rutas y constantes globales."""
import os
from pathlib import Path

APP_NAME = "LBM digital"
CURRENCY_SYMBOL = "₡"
TIMEZONE_NAME = "America/Costa_Rica"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"

FISCAL_NOTICE = (
    "Documento de control interno. No es un comprobante fiscal ni sustituye "
    "las obligaciones tributarias del negocio."
)


def data_dir() -> Path:
    """Carpeta de la base de datos viva.

    Se guarda FUERA de Documentos a propósito: en Windows 11 esa carpeta suele
    estar sincronizada con OneDrive, y sincronizar una base SQLite en uso
    puede corromperla. Los respaldos e informes sí van a Documentos.
    """
    env = os.environ.get("LBM_DATA_DIR")
    if env:
        return Path(env)
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path.home() / ".local" / "share"
    return base / "LBM digital"


def documents_dir() -> Path:
    """Carpeta visible para el usuario (respaldos, informes)."""
    env = os.environ.get("LBM_DOCS_DIR")
    if env:
        return Path(env)
    return Path.home() / "Documents" / "LBM digital"


def db_path() -> Path:
    return data_dir() / "lbm.db"


def reports_dir() -> Path:
    return documents_dir() / "Informes"


def backups_dir() -> Path:
    return documents_dir() / "Respaldos"


def tmp_dir() -> Path:
    return data_dir() / "tmp"


def logs_dir() -> Path:
    return data_dir() / "logs"


def ensure_dirs():
    for d in (data_dir(), documents_dir(), reports_dir(), backups_dir(), tmp_dir(), logs_dir()):
        d.mkdir(parents=True, exist_ok=True)
