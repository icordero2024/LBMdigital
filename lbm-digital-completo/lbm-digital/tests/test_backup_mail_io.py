import csv
import io
import smtplib
import socket
import zipfile
from datetime import timedelta

import pytest

from app import clock, config, db
from app.errors import LBMError, NotFoundError, ValidationError
from app.services import backup, cash, drafts, inventory_io, mailer, products, reports, sales, security


def seed(conn):
    p = products.create_product(conn, name="Cuaderno", price=1500, stock_milli=10000, barcode="7501")
    cash.open_cash(conn, 20000)
    d = drafts.create_draft(conn)
    drafts.add_product(conn, d, p["id"], 2000)
    sales.finalize_sale(conn, d, "efectivo", cash_received=5000)
    return p


# ---------------- respaldos ----------------
def test_backup_has_data_but_no_secrets(conn):
    seed(conn)
    security.set_initial_pin(conn, "4827")
    mailer.save_config(conn, host="smtp.gmail.com", port=587, user="bazar@gmail.com",
                       recipient="dueno@gmail.com", password=None)
    b = backup.create_backup(conn, "manual")
    assert b["verified"] == 1 and b["exists"] and b["filename"].endswith("_manual.lbmbackup")
    with zipfile.ZipFile(b["path"]) as z:
        assert set(z.namelist()) == {"lbm.db", "manifest.json"}
        z.extract("lbm.db", config.tmp_dir())
    c = db.connect(config.tmp_dir() / "lbm.db")
    assert c.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1
    sec = c.execute("SELECT * FROM app_security").fetchone()
    assert sec["pin_hash"] is None and sec["pin_salt"] is None
    assert c.execute("SELECT 1 FROM settings WHERE key='smtp_user'").fetchone() is None
    assert c.execute("SELECT value FROM settings WHERE key='report_recipient'").fetchone()[0] == "dueno@gmail.com"
    raw = (config.tmp_dir() / "lbm.db").read_bytes()
    assert b"bazar@gmail.com" not in raw
    assert security.is_pin_set(conn)                   # el original conserva su PIN


def test_restore_on_other_computer_keeps_local_pin_and_replaces_data(tmp_path, conn, monkeypatch):
    seed(conn)
    b = backup.create_backup(conn, "manual")
    # "otra computadora": base nueva con su propio PIN y otros datos
    c2 = db.open_database(tmp_path / "otra" / "lbm.db")
    security.set_initial_pin(c2, "7391")
    products.create_product(c2, name="Solo en la otra", price=100)
    res = backup.restore_backup(c2, b["path"])
    assert [p["name"] for p in products.list_products(c2)] == ["Cuaderno"]
    assert c2.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 1
    assert security.verify_pin(c2, "7391") is True      # el PIN de la computadora nueva se conserva
    assert db.integrity_ok(c2)
    assert res["safety"].endswith("antes-de-restaurar.lbmbackup")
    assert any(x["reason"] == "pre_restauracion" for x in backup.list_backups(c2))
    assert c2.execute("SELECT COUNT(*) FROM audit_log WHERE action='respaldo_restaurado'").fetchone()[0] == 1
    c2.execute("SELECT 1 FROM sales").fetchone()
    sales.get_sale_by_number(c2, 1)                      # y sigue funcionando
    assert cash.get_open_session(c2) is not None


def test_restore_rejects_bad_files_and_keeps_current_data(tmp_path, conn):
    seed(conn)
    b = backup.create_backup(conn, "manual")
    junk = tmp_path / "x.lbmbackup"
    junk.write_bytes(b"no soy un zip")
    with pytest.raises(LBMError):
        backup.restore_backup(conn, junk)
    tampered = tmp_path / "t.lbmbackup"                  # base alterada pero manifiesto original
    with zipfile.ZipFile(b["path"]) as zin, zipfile.ZipFile(tampered, "w") as zout:
        zout.writestr("manifest.json", zin.read("manifest.json"))
        zout.writestr("lbm.db", zin.read("lbm.db") + b"x")
    with pytest.raises(LBMError) as e:
        backup.restore_backup(conn, tampered)
    assert e.value.code == "respaldo_danado"
    with pytest.raises(NotFoundError):
        backup.restore_backup(conn, tmp_path / "nada.lbmbackup")
    assert len(products.list_products(conn)) == 1 and conn.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 1
    assert not any(x["reason"] == "pre_restauracion" for x in backup.list_backups(conn))   # ni siquiera se tocó


def test_restore_failure_midway_leaves_data_intact(tmp_path, conn, monkeypatch):
    seed(conn)
    b = backup.create_backup(conn, "manual")
    products.create_product(conn, name="Posterior", price=200)
    monkeypatch.setattr(db, "migrate", lambda c, *a, **k: (_ for _ in ()).throw(RuntimeError("falla")))
    with pytest.raises(RuntimeError):
        backup.restore_backup(conn, b["path"])
    assert {p["name"] for p in products.list_products(conn)} == {"Cuaderno", "Posterior"}


def test_retention_keeps_recent_and_monthly(conn):
    products.create_product(conn, name="x", price=100)
    for _ in range(35):
        backup.create_backup(conn, "manual")
        clock.advance(86400)
    rows = backup.list_backups(conn)
    assert len(rows) == 30 and all(r["exists"] for r in rows)
    assert len(list(config.backups_dir().glob("*.lbmbackup"))) == 30
    # un respaldo por mes de meses anteriores sobrevive aunque no esté entre los 30 recientes
    clock.advance(86400 * 70)
    for _ in range(31):
        backup.create_backup(conn, "manual")
        clock.advance(3600)
    months = {clock.local_date(r["created_at"])[:7] for r in backup.list_backups(conn)}
    assert len(months) >= 2


def test_ensure_recent_backup(conn):
    assert backup.ensure_recent_backup(conn) is None           # sin datos no respalda
    products.create_product(conn, name="x", price=100)
    assert backup.ensure_recent_backup(conn)["reason"] == "inicio"
    assert backup.ensure_recent_backup(conn) is None           # ya hay uno reciente
    clock.advance(25 * 3600)
    assert backup.ensure_recent_backup(conn) is not None


def test_copy_to_usb_verifies_hash(tmp_path, conn):
    products.create_product(conn, name="x", price=100)
    ids = [backup.create_backup(conn, "manual")["id"]]
    clock.advance(5)
    ids.append(backup.create_backup(conn, "manual")["id"])
    usb = tmp_path / "USB"
    usb.mkdir()
    assert backup.last_usb_copy(conn) is None
    assert backup.copy_to_folder(conn, backup.recent_ids(conn, 5), usb) == 2
    copied = list((usb / "LBM digital respaldos").glob("*.lbmbackup"))
    assert len(copied) == 2 and backup.last_usb_copy(conn)
    assert backup.verify_backup_file(copied[0])["app"] == "LBM digital"
    with pytest.raises(ValidationError):
        backup.copy_to_folder(conn, ids, tmp_path / "no_existe")
    row = backup.get_backup(conn, ids[0])
    assert row["usb_target"] == str(usb)


# ---------------- correo ----------------
class FakeKeyring:
    store = {}

    @classmethod
    def set_password(cls, s, u, p): cls.store[(s, u)] = p

    @classmethod
    def get_password(cls, s, u): return cls.store.get((s, u))


class FakeSMTP:
    sent, mode = [], "ok"

    def __init__(self, host, port, timeout=None, **kw):
        if FakeSMTP.mode == "offline":
            raise socket.gaierror("sin red")

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def starttls(self, **kw): pass

    def login(self, user, pw):
        if FakeSMTP.mode == "auth":
            raise smtplib.SMTPAuthenticationError(535, b"bad")
        FakeSMTP.login_used = (user, pw)

    def send_message(self, msg): FakeSMTP.sent.append(msg)


@pytest.fixture
def mail(monkeypatch, conn):
    FakeKeyring.store, FakeSMTP.sent, FakeSMTP.mode = {}, [], "ok"
    monkeypatch.setattr(mailer, "_keyring", lambda: FakeKeyring)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    mailer.save_config(conn, host="smtp.gmail.com", port=587, user="bazar@gmail.com",
                       recipient="dueno@gmail.com", password="abcd efgh ijkl mnop")
    return conn


def closed_session(conn):
    seed(conn)
    return cash.close_cash(conn, 21500)


def test_mail_config_validation_and_secret_storage(conn, monkeypatch):
    monkeypatch.setattr(mailer, "_keyring", lambda: FakeKeyring)
    FakeKeyring.store = {}
    with pytest.raises(ValidationError):
        mailer.save_config(conn, host="smtp.gmail.com", port=587, user="mal", recipient="a@b.com")
    with pytest.raises(ValidationError):
        mailer.save_config(conn, host="smtp.gmail.com", port="x", user="a@b.com", recipient="a@b.com")
    assert not mailer.get_config(conn)["configured"]
    mailer.save_config(conn, host="smtp.gmail.com", port=587, user="a@b.com", recipient="c@d.com",
                       password="abcd efgh ijkl mnop")
    cfg = mailer.get_config(conn)
    assert cfg["configured"] and cfg["has_password"]
    assert FakeKeyring.store[("LBM digital", "a@b.com")] == "abcdefghijklmnop"
    dump = " ".join(str(tuple(r)) for r in conn.execute("SELECT * FROM settings UNION ALL SELECT id,action FROM audit_log"))
    assert "abcdefghijklmnop" not in dump
    with pytest.raises(ValidationError):
        settings_forbidden(conn)


def settings_forbidden(conn):
    from app.services import settings
    settings.set_value(conn, "smtp_password", "x")


def test_send_report_ok_with_attachments(mail):
    sid = closed_session(mail)
    res = mailer.send_report(mail, sid, include_csv=True)
    assert res["ok"] and "dueno@gmail.com" in res["message"]
    msg = FakeSMTP.sent[0]
    names = sorted(p.get_filename() for p in msg.iter_attachments())
    assert len(names) == 2 and any(n.endswith(".pdf") for n in names) and any(n.endswith(".csv") for n in names)
    body = msg.get_body().get_content()
    assert "TOTAL DE VENTAS" in body and "no es un comprobante fiscal" in body.lower()
    assert FakeSMTP.login_used == ("bazar@gmail.com", "abcdefghijklmnop")
    assert mail.execute("SELECT status FROM email_outbox").fetchone()[0] == "enviado"
    assert mailer.pending_count(mail) == 0


def test_send_pdf_only(mail):
    sid = closed_session(mail)
    mailer.send_report(mail, sid, include_csv=False)
    assert len(list(FakeSMTP.sent[0].iter_attachments())) == 1


def test_offline_keeps_report_and_retries_later(mail):
    sid = closed_session(mail)
    FakeSMTP.mode = "offline"
    res = mailer.send_report(mail, sid)
    assert not res["ok"] and "internet" in res["message"]
    assert mailer.pending_count(mail) == 1 and (config.reports_dir() / f"{reports.report_basename(reports.get_report(mail, sid))}.pdf").exists()
    assert mailer.retry_pending(mail) == {"sent": 0, "failed": 1}
    FakeSMTP.mode = "ok"
    assert mailer.retry_pending(mail) == {"sent": 1, "failed": 0}
    assert mailer.pending_count(mail) == 0 and len(FakeSMTP.sent) == 1


def test_auth_error_and_missing_config(mail, conn):
    sid = closed_session(mail)
    FakeSMTP.mode = "auth"
    res = mailer.send_report(mail, sid)
    assert not res["ok"] and "contraseña de aplicación" in res["message"]
    FakeKeyring.store = {}
    with pytest.raises(ValidationError):
        mailer.send_report(mail, sid)


def test_local_operation_needs_no_mail(conn):
    sid = closed_session(conn)                         # sin correo configurado todo funciona
    pdf, _ = reports.save_report_files(conn, sid)
    assert pdf.exists()
    with pytest.raises(ValidationError):
        mailer.send_report(conn, sid)


# ---------------- importar / exportar ----------------
def test_export_roundtrip_opens_in_excel_format(conn):
    products.create_product(conn, name="Lápiz", price=300, stock_milli=12000, barcode="7501")
    products.create_product(conn, name="Tela", price=1200, sell_mode="medida", unit_label="m", stock_milli=12500)
    data = inventory_io.export_csv_bytes(conn)
    assert data.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))
    assert rows[0] == inventory_io.HEADERS
    assert ["Tela", "", "1200", "12,5", "medida", "m"] in rows
    # importar a una base vacía reproduce el inventario
    c2 = db.open_database(config.data_dir() / "otra.db")
    parsed = inventory_io.parse_import(c2, data)
    assert parsed["counts"] == {"crear": 2, "actualizar": 0, "sin_cambios": 0, "error": 0}
    inventory_io.apply_import(c2, inventory_io.save_preview(parsed))
    tela = [p for p in products.list_products(c2) if p["name"] == "Tela"][0]
    assert tela["stock_milli"] == 12500 and tela["unit_label"] == "m"
    again = inventory_io.parse_import(c2, data)
    assert again["counts"]["sin_cambios"] == 2 and again["counts"]["crear"] == 0


def test_import_preview_update_create_and_errors(conn):
    a = products.create_product(conn, name="Lápiz", price=300, stock_milli=5000, barcode="7501")
    products.create_product(conn, name="Borrador", price=200)
    csv_text = ("nombre;codigo_barras;precio;cantidad\n"
                "Lápiz grande;7501;350;8\n"          # actualiza por código
                "Borrador;;200;0\n"                   # sin cambios, por nombre
                "Regla;;500;4\n")                     # nuevo
    p = inventory_io.parse_import(conn, csv_text.encode())
    assert p["counts"] == {"crear": 1, "actualizar": 1, "sin_cambios": 1, "error": 0}
    res = inventory_io.apply_import(conn, inventory_io.save_preview(p))
    assert res == {"creados": 1, "actualizados": 1, "sin_cambios": 1}
    got = products.get_product(conn, a["id"])
    assert (got["name"], got["price"], got["stock_milli"]) == ("Lápiz grande", 350, 8000)
    assert conn.execute("SELECT COUNT(*) FROM inventory_movements WHERE type='importacion'").fetchone()[0] == 2


def test_import_errors_block_everything(conn):
    products.create_product(conn, name="Lápiz", price=300, barcode="7501")
    bad = ("nombre,codigo_barras,precio,cantidad,se_vende_por,unidad\n"
           "Nuevo,7502,100,1,unidad,\n"
           "Repetido,7502,100,1,unidad,\n"             # código repetido en el archivo
           "Sin precio,,abc,1,unidad,\n"
           "Cinta,,100,1.5,unidad,\n"                  # decimales en artículo por unidad
           "Tela,,100,1.5,medida,\n"                   # falta unidad
           "Excel,7.50123E+12,100,1,unidad,\n"
           "Mal modo,,100,1,peso,\n")
    p = inventory_io.parse_import(conn, bad.encode())
    assert p["counts"]["error"] == 6 and p["counts"]["crear"] == 1
    errs = " ".join(" ".join(r["errors"]) for r in p["rows"])
    assert "repetido" in errs and "notación científica" in errs and "entero" in errs
    with pytest.raises(ValidationError):
        inventory_io.apply_import(conn, inventory_io.save_preview(p))
    assert len(products.list_products(conn)) == 1
    for junk in (b"", b"a;b\n1;2\n"):
        with pytest.raises(ValidationError):
            inventory_io.parse_import(conn, junk)
    with pytest.raises(NotFoundError):
        inventory_io.load_preview("../../etc/passwd")


def test_import_barcode_conflict_with_other_product(conn):
    products.create_product(conn, name="Lápiz", price=300, barcode="111")
    p = inventory_io.parse_import(conn, b"nombre;codigo_barras;precio\nLapiz;222;300\n")
    assert p["counts"]["error"] == 1 and "otro código" in p["rows"][0]["errors"][0]


def test_import_cp1252_file(conn):
    p = inventory_io.parse_import(conn, "nombre;precio\nCuaderno año;1500\n".encode("cp1252"))
    assert p["rows"][0]["name"] == "Cuaderno año"
