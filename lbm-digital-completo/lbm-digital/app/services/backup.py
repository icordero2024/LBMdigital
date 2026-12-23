"""Respaldos (.lbmbackup = zip con la base + manifiesto), retención, copia a USB y restauración.
Los respaldos NUNCA incluyen el PIN ni las credenciales de correo."""
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from pathlib import Path

from .. import clock, config, db
from ..db import transaction
from ..errors import LBMError, NotFoundError, ValidationError
from . import audit, settings

FORMAT = 1
SENSITIVE_SETTINGS = ("smtp_user",)
_SLUGS = {"cierre_caja": "cierre-caja", "inicio": "inicio", "manual": "manual",
          "pre_restauracion": "antes-de-restaurar"}
REASON_LABELS = {"cierre_caja": "Al cerrar caja", "inicio": "Al iniciar", "manual": "Manual",
                 "pre_restauracion": "Antes de restaurar"}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _extract_and_verify(path, tmpdir):
    path = Path(path)
    if not path.exists():
        raise NotFoundError("No se encontró el archivo de respaldo.")
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if not {"manifest.json", "lbm.db"} <= names:
                raise LBMError("Este archivo no es un respaldo válido de LBM digital.", code="respaldo_invalido")
            manifest = json.loads(z.read("manifest.json").decode("utf-8"))
            z.extract("lbm.db", tmpdir)
    except zipfile.BadZipFile:
        raise LBMError("Este archivo no es un respaldo válido de LBM digital.", code="respaldo_invalido")
    dbfile = Path(tmpdir) / "lbm.db"
    if manifest.get("app") != "LBM digital" or sha256_file(dbfile) != manifest.get("db_sha256"):
        raise LBMError("El respaldo está dañado o fue modificado (la verificación no coincide).", code="respaldo_danado")
    c = sqlite3.connect(f"file:{dbfile}?mode=ro", uri=True)
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise LBMError("El respaldo está dañado (falló la revisión de integridad).", code="respaldo_danado")
    finally:
        c.close()
    return manifest, dbfile


def verify_backup_file(path):
    tmp = tempfile.mkdtemp(dir=_tmp())
    try:
        return _extract_and_verify(path, tmp)[0]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _tmp():
    config.ensure_dirs()
    return config.tmp_dir()


def create_backup(conn, reason="manual"):
    if reason not in _SLUGS:
        raise ValueError(reason)
    config.ensure_dirs()
    now = clock.now_iso()
    name = f"LBM_{clock.to_local(now):%Y-%m-%d_%H-%M-%S}_{_SLUGS[reason]}.lbmbackup"
    final = config.backups_dir() / name
    tmpdir = tempfile.mkdtemp(dir=config.tmp_dir())
    try:
        dbcopy = Path(tmpdir) / "lbm.db"
        dst = sqlite3.connect(str(dbcopy))
        conn.backup(dst)
        dst.execute("UPDATE app_security SET pin_hash=NULL, pin_salt=NULL, kdf_params=NULL, failed_attempts=0, "
                    "locked_until=NULL, last_failed_at=NULL")
        for k in SENSITIVE_SETTINGS:
            dst.execute("DELETE FROM settings WHERE key=?", (k,))
        dst.commit()
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        dst.execute("PRAGMA journal_mode=DELETE")
        dst.close()
        if not ok:
            raise LBMError("No se pudo crear el respaldo: la base de datos no pasó la revisión de integridad.")
        manifest = {"format": FORMAT, "app": "LBM digital", "schema_version": db.schema_version(conn),
                    "created_at": now, "reason": reason, "db_sha256": sha256_file(dbcopy),
                    "excluded": ["PIN", "usuario y contraseña de correo"]}
        part = final.with_suffix(".part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(dbcopy, "lbm.db")
            z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        os.replace(part, final)
        verify_backup_file(final)
        size, digest = final.stat().st_size, sha256_file(final)
    except Exception:
        final.unlink(missing_ok=True)
        final.with_suffix(".part").unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    with transaction(conn):
        bid = conn.execute("INSERT INTO backups(filename,created_at,reason,size_bytes,sha256,verified) "
                           "VALUES (?,?,?,?,?,1)", (name, now, reason, size, digest)).lastrowid
        audit.log(conn, "respaldo_creado", "backups", bid, {"motivo": reason, "archivo": name})
    apply_retention(conn)
    return get_backup(conn, bid)


def get_backup(conn, backup_id):
    r = conn.execute("SELECT * FROM backups WHERE id=?", (backup_id,)).fetchone()
    if not r:
        raise NotFoundError("No se encontró el respaldo.")
    return _decorate(r)


def _decorate(r):
    d = dict(r)
    p = config.backups_dir() / d["filename"]
    d["path"] = p
    d["exists"] = p.exists()
    d["reason_label"] = REASON_LABELS.get(d["reason"], d["reason"])
    d["size_display"] = f"{(d['size_bytes'] or 0) / 1024:,.0f} KB".replace(",", "\u00a0")
    return d


def list_backups(conn):
    return [_decorate(r) for r in conn.execute("SELECT * FROM backups ORDER BY created_at DESC, id DESC")]


def apply_retention(conn):
    keep_recent = settings.get_int(conn, "backup_keep_recent", 30)
    keep_monthly = settings.get_int(conn, "backup_keep_monthly", 12)
    rows = conn.execute("SELECT * FROM backups WHERE verified=1 ORDER BY created_at DESC, id DESC").fetchall()
    keep = {r["id"] for r in rows[:max(1, keep_recent)]}
    months = set()
    for r in rows:
        m = clock.local_date(r["created_at"])[:7]
        if m not in months and len(months) < keep_monthly:
            months.add(m)
            keep.add(r["id"])
    removed = 0
    for r in rows:
        if r["id"] not in keep:
            (config.backups_dir() / r["filename"]).unlink(missing_ok=True)
            with transaction(conn):
                conn.execute("DELETE FROM backups WHERE id=?", (r["id"],))
            removed += 1
    return removed


def ensure_recent_backup(conn, hours=24):
    last = conn.execute("SELECT MAX(created_at) m FROM backups").fetchone()["m"]
    if last and (clock.now_utc() - clock.parse_iso(last)).total_seconds() < hours * 3600:
        return None
    if not conn.execute("SELECT 1 FROM products UNION ALL SELECT 1 FROM sales LIMIT 1").fetchone():
        return None
    return create_backup(conn, "inicio")


# ---------------- USB ----------------
def list_removable_drives():
    drives = []
    if os.name == "nt":
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                root = f"{chr(65 + i)}:\\"
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 2:  # DRIVE_REMOVABLE
                    drives.append(root)
    return drives


def copy_to_folder(conn, backup_ids, folder):
    folder = Path(str(folder).strip().strip('"'))
    if not str(folder) or not folder.exists() or not folder.is_dir():
        raise ValidationError("No se encontró la memoria USB o la carpeta. Conecte la memoria e intente de nuevo.")
    dest_dir = folder / "LBM digital respaldos"
    try:
        dest_dir.mkdir(exist_ok=True)
    except OSError as e:
        raise LBMError(f"No se pudo escribir en esa ubicación: {e.strerror or e}")
    done = 0
    for bid in backup_ids:
        b = get_backup(conn, bid)
        if not b["exists"]:
            raise NotFoundError(f"El archivo {b['filename']} ya no está en la computadora.")
        dest = dest_dir / b["filename"]
        try:
            shutil.copy2(b["path"], dest)
            if sha256_file(dest) != b["sha256"]:
                dest.unlink(missing_ok=True)
                raise LBMError("La copia no coincide con el original (verificación fallida). Intente con otra memoria USB.")
        except OSError as e:
            raise LBMError(f"No se pudo copiar el respaldo: {e.strerror or e}")
        with transaction(conn):
            conn.execute("UPDATE backups SET usb_copied_at=?, usb_target=? WHERE id=?",
                         (clock.now_iso(), str(folder), bid))
        done += 1
    return done


def recent_ids(conn, n=5):
    return [r["id"] for r in conn.execute(
        "SELECT id FROM backups WHERE verified=1 ORDER BY created_at DESC, id DESC LIMIT ?", (n,))]


def last_usb_copy(conn):
    return conn.execute("SELECT MAX(usb_copied_at) m FROM backups").fetchone()["m"]


# ---------------- restaurar ----------------
def restore_backup(conn, path):
    """Valida, hace un respaldo de seguridad de lo actual y recién entonces reemplaza los datos.
    Conserva el PIN y el usuario de correo de ESTA computadora. El PIN se verifica antes."""
    config.ensure_dirs()
    tmp = tempfile.mkdtemp(dir=config.tmp_dir())
    try:
        manifest, dbfile = _extract_and_verify(path, tmp)
        if manifest.get("format", 0) > FORMAT or manifest.get("schema_version", 0) > db.schema_version(conn):
            raise LBMError("Este respaldo viene de una versión más nueva de LBM digital. Actualice el programa primero.")
        safety = create_backup(conn, "pre_restauracion")  # si falla, no se toca nada
        work = db.connect(dbfile)
        try:
            db.migrate(work)
            sec = conn.execute("SELECT * FROM app_security WHERE id=1").fetchone()
            work.execute("UPDATE app_security SET pin_hash=?,pin_salt=?,kdf_params=?,failed_attempts=?,locked_until=?,"
                         "last_failed_at=?,updated_at=? WHERE id=1",
                         (sec["pin_hash"], sec["pin_salt"], sec["kdf_params"], sec["failed_attempts"],
                          sec["locked_until"], sec["last_failed_at"], sec["updated_at"]))
            for k in SENSITIVE_SETTINGS:
                row = conn.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
                work.execute("DELETE FROM settings WHERE key=?", (k,))
                if row:
                    work.execute("INSERT INTO settings(key,value) VALUES (?,?)", (k, row["value"]))
            work.execute("DELETE FROM backups")
            for r in conn.execute("SELECT * FROM backups"):
                work.execute("INSERT INTO backups(id,filename,created_at,reason,size_bytes,sha256,verified,"
                             "usb_copied_at,usb_target) VALUES (?,?,?,?,?,?,?,?,?)",
                             (r["id"], r["filename"], r["created_at"], r["reason"], r["size_bytes"], r["sha256"],
                              r["verified"], r["usb_copied_at"], r["usb_target"]))
            work.execute("INSERT INTO audit_log(at,action,entity,entity_id,details) VALUES (?,?,?,?,?)",
                         (clock.now_iso(), "respaldo_restaurado", "backups", None,
                          json.dumps({"archivo": Path(path).name, "creado": manifest.get("created_at"),
                                      "copia_de_seguridad": safety["filename"]}, ensure_ascii=False)))
            work.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            work.backup(conn)
        finally:
            work.close()
        conn.execute("PRAGMA journal_mode=WAL")
        if not db.integrity_ok(conn):
            raise LBMError("La restauración terminó pero la revisión de integridad falló. "
                           f"Restaure la copia de seguridad {safety['filename']}.")
        return {"safety": safety["filename"], "created_at": manifest.get("created_at")}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
