import io
import json
import re

import pytest

from app.web import create_app
from app.services import products, security

PIN = "4827"


@pytest.fixture
def client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


def cx():
    from app import config, db
    return db.connect(config.db_path())


def post(c, url, data=None, follow=True, **kw):
    return c.post(url, data=data or {}, follow_redirects=follow, **kw)


def api(c, did, path, body=None, method="post"):
    r = getattr(c, method)(f"/api/borrador/{did}/{path}", json=body or {})
    return r.status_code, r.get_json()


def text(r):
    return r.get_data(as_text=True)


def test_all_main_pages_render(client):
    for url in ("/", "/caja", "/vender", "/inventario", "/inventario/nuevo", "/inventario/importar", "/gastos",
                "/historial", "/informes", "/respaldos", "/ajustes", "/ping", "/caja/cerrar"):
        r = client.get(url)
        assert r.status_code in (200, 400), (url, r.status_code)
    assert "Registrar venta" in text(client.get("/"))
    assert "Abrir caja" in text(client.get("/vender"))


def test_host_and_origin_protection(client):
    assert client.get("/", headers={"Host": "evil.com"}).status_code == 400
    r = client.post("/caja/abrir", data={"amount": "1"}, headers={"Origin": "http://evil.com"})
    assert r.status_code == 403


def test_full_day_through_the_web_ui(client):
    # PIN, caja y artículos
    post(client, "/ajustes/pin/crear", {"pin": PIN, "pin2": PIN})
    assert security.is_pin_set(cx())
    r = post(client, "/inventario/nuevo", {"name": "Cuaderno", "barcode": "7501", "price": "1500", "sell_mode": "unidad", "stock": "5"})
    assert "se guardó en el inventario" in text(r)
    r = post(client, "/inventario/nuevo", {"name": "Tela", "price": "1200", "sell_mode": "medida", "unit_label": "m", "stock": "10,5"})
    assert "Tela" in text(r)
    dup = post(client, "/inventario/nuevo", {"name": "cuaderno", "price": "900", "sell_mode": "unidad", "stock": "1"})
    assert "Ya hay un artículo con ese nombre" in text(dup) and "de todos modos" in text(dup)
    dupe_code = post(client, "/inventario/nuevo", {"name": "Otro", "barcode": "7501", "price": "900", "sell_mode": "unidad"})
    assert "ya lo usa" in text(dupe_code)
    assert "Abrir caja" in text(client.get("/vender"))
    r = post(client, "/caja/abrir", {"amount": "20 000"})
    assert "Caja abierta" in text(r) and 'id="sell"' in text(r)

    # pantalla de venta (API)
    m = re.search(r'data-draft="(\d+)"', text(client.get("/vender")))
    did = int(m.group(1))
    code, j = api(client, did, "escanear", {"text": "7501"})
    assert code == 200 and j["draft"]["total"] == 1500
    code, j = api(client, did, "escanear", {"text": "7501"})
    assert j["draft"]["items"][0]["quantity_milli"] == 2000
    code, j = api(client, did, "escanear", {"text": "tela"})
    tela = j["results"][0]
    assert tela["sell_mode"] == "medida"
    code, j = api(client, did, "agregar", {"product_id": tela["id"], "quantity": "2,5"})
    assert j["draft"]["total"] == 3000 + 3000
    code, j = api(client, did, "agregar", {"product_id": tela["id"], "quantity": "x"})
    assert code == 400 and "cantidad" in j["error"].lower()
    code, j = api(client, did, "manual", {"name": "Bolsa", "quantity": "2", "price": "250"})
    assert j["draft"]["total"] == 6500
    code, j = api(client, did, "manual", {"name": "", "quantity": "1", "price": "5"})
    assert code == 400
    # el carrito persiste: recargar la página lo muestra
    assert "Bolsa" in text(client.get(f"/vender?borrador={did}"))
    items = json.loads(re.search(r'id="draft-data">(.*?)</script>', text(client.get("/vender")), re.S).group(1))["items"]
    bolsa = [i for i in items if i["name"] == "Bolsa"][0]
    code, j = api(client, did, f"item/{bolsa['id']}", {"quantity": "1,5"})
    assert code == 400                                          # unidad: sin decimales
    code, j = api(client, did, f"item/{bolsa['id']}", {"quantity": "3"})
    assert j["draft"]["total"] == 3000 + 3000 + 750
    code, j = api(client, did, f"item/{bolsa['id']}", method="delete")
    assert j["draft"]["total"] == 6000

    # cobro en efectivo con vuelto
    code, j = api(client, did, "cobrar", {"method": "efectivo", "cash_received": "5000"})
    assert code == 400 and "Faltan" in j["error"]
    code, j = api(client, did, "cobrar", {"method": "efectivo", "cash_received": "10 000"})
    assert code == 200 and j["sale"]["change_display"] == "₡4\u00a0000" and j["sale"]["number"] == 1
    code, j = api(client, did, "cobrar", {"method": "efectivo", "cash_received": "10000"})
    assert code == 400 and "ya no está en proceso" in j["error"]       # sin doble cobro

    # tarjeta y SINPE
    for method, extra, total in (("tarjeta", {}, 1500), ("sinpe", {"sinpe_name": "Ana Mora"}, 1500)):
        did2 = int(re.search(r'data-draft="(\d+)"', text(client.get("/vender"))).group(1))
        api(client, did2, "escanear", {"text": "7501"})
        code, j = api(client, did2, "cobrar", dict({"method": method}, **extra))
        assert code == 200, j
    did3 = int(re.search(r'data-draft="(\d+)"', text(client.get("/vender"))).group(1))
    api(client, did3, "escanear", {"text": "7501"})
    code, j = api(client, did3, "cobrar", {"method": "sinpe", "sinpe_name": " "})
    assert code == 400
    post(client, f"/vender/{did3}/descartar")

    # inventario descontado
    inv = text(client.get("/inventario"))
    assert "Cuaderno" in inv and "Quedan pocas" in inv                 # 5 - 4 = 1 (mínimo 3)
    # gastos
    r = post(client, "/gastos/nuevo", {"description": "Agente", "amount": "1000", "payment_method": "efectivo"})
    assert "Gasto registrado" in text(r)
    post(client, "/gastos/nuevo", {"description": "Luz", "amount": "3000", "payment_method": "otro"})

    # historial + anulación con PIN
    h = text(client.get("/historial"))
    assert "Ana" not in h and h.count("/historial/") >= 3
    d = text(client.get("/historial/2"))
    assert "Anular esta venta" in d
    r = post(client, "/historial/2/anular", {"pin": "9999", "reason": "error"})
    assert "PIN incorrecto" in text(r)
    r = post(client, "/historial/2/anular", {"pin": PIN, "reason": "Cliente se arrepintió"})
    assert "anulada" in text(r).lower() and "recuperado" in text(r)

    # cierre de caja: primero cuenta, después comparación
    page = text(client.get("/caja/cerrar"))
    assert "esperado" not in page.lower()
    r = post(client, "/caja/cerrar/revisar", {"counted": "30 000"})
    assert "Efectivo esperado" in text(r) and "Efectivo contado" in text(r)
    r = post(client, "/caja/cerrar/confirmar", {"counted": "30000"})
    html = text(r)
    assert "Informe de cierre de caja" in html and "Caja cerrada" in html
    assert "no es un comprobante fiscal" in html.lower()
    sid = int(re.search(r"/informes/(\d+)\.pdf", html).group(1))
    pdf = client.get(f"/informes/{sid}.pdf")
    assert pdf.status_code == 200 and pdf.data.startswith(b"%PDF")
    csvr = client.get(f"/informes/{sid}.csv")
    assert csvr.data.startswith(b"\xef\xbb\xbfnumero;")
    assert "Cierre_caja" in csvr.headers["Content-Disposition"]
    assert "Informe" in text(client.get("/informes")) and "N.º 1" in text(client.get("/informes"))
    # el cierre dejó respaldo automático
    assert "Al cerrar caja" in text(client.get("/respaldos"))
    # sin caja abierta ya no hay ventas
    assert "caja está cerrada" in text(client.get("/vender"))


def test_inventory_edit_stock_delete_and_csv_flow(client):
    post(client, "/inventario/nuevo", {"name": "Lápiz", "price": "300", "sell_mode": "unidad", "stock": "12"})
    conn = cx()
    pid = products.list_products(conn)[0]["id"]
    r = post(client, f"/inventario/{pid}/editar", {"name": "Lápiz HB", "price": "350", "sell_mode": "unidad", "min_stock": "5"})
    assert "Cambios guardados" in text(r) and "Lápiz HB" in text(r)
    assert "Corregir existencias" in text(client.get(f"/inventario/{pid}/editar"))
    r = post(client, f"/inventario/{pid}/existencias", {"stock": "3", "note": "Conteo"})
    assert "Existencias corregidas" in text(r) and "Quedan pocas" in text(r)
    csv_bytes = client.get("/inventario/exportar.csv").data
    assert b"nombre;codigo_barras" in csv_bytes and "Lápiz HB".encode() in csv_bytes
    new = csv_bytes.replace("Lápiz HB".encode(), "Lápiz HB".encode()) + "Regla;;500;4;unidad;\r\n".encode()
    r = post(client, "/inventario/importar", {"file": (io.BytesIO(new), "inv.csv")}, content_type="multipart/form-data")
    assert "Se crearán 1" in text(r)
    token = re.search(r'name="token" value="([0-9a-f]+)"', text(r)).group(1)
    post(client, "/ajustes/pin/crear", {"pin": PIN, "pin2": PIN})
    r = post(client, "/inventario/importar/aplicar", {"token": token, "pin": "0000"})
    assert "PIN incorrecto" in text(r)
    r = post(client, "/inventario/importar/aplicar", {"token": token, "pin": PIN})
    assert "Importación lista" in text(r) and "Regla" in text(r)
    r = post(client, f"/inventario/{pid}/eliminar")
    assert "se eliminó" in text(r)


def test_backup_restore_and_pin_lock_via_web(client, tmp_path):
    post(client, "/ajustes/pin/crear", {"pin": PIN, "pin2": "1111"})
    assert not security.is_pin_set(cx())
    post(client, "/ajustes/pin/crear", {"pin": PIN, "pin2": PIN})
    post(client, "/inventario/nuevo", {"name": "Dato", "price": "100", "sell_mode": "unidad", "stock": "1"})
    r = post(client, "/respaldos/crear")
    assert "Respaldo creado y verificado" in text(r)
    from app.services import backup
    path = backup.list_backups(cx())[0]["path"]
    post(client, "/inventario/nuevo", {"name": "Posterior", "price": "100", "sell_mode": "unidad"})
    data = {"file": (io.BytesIO(path.read_bytes()), "r.lbmbackup"), "pin": PIN, "understand": "1"}
    r = post(client, "/respaldos/restaurar", dict(data, pin="0000", file=(io.BytesIO(path.read_bytes()), "r.lbmbackup")),
             content_type="multipart/form-data")
    assert "PIN incorrecto" in text(r) and "Posterior" in text(client.get("/inventario"))
    r = post(client, "/respaldos/restaurar", data, content_type="multipart/form-data")
    assert "Datos restaurados" in text(r)
    inv = text(client.get("/inventario"))
    assert "Dato" in inv and "Posterior" not in inv
    for _ in range(3):
        r = post(client, "/ajustes/pin/cambiar", {"current": "0000", "new1": "7391", "new2": "7391"})
    assert "espere" in text(r).lower()
    usb = tmp_path / "usb"
    usb.mkdir()
    r = post(client, "/respaldos/usb", {"folder_custom": str(usb)})
    assert "Copia verificada correctamente" in text(r)


def test_error_pages_are_friendly(client):
    assert "No existe la venta" in text(client.get("/historial/999"))
    r = client.get("/no-existe")
    assert r.status_code == 404 and "No se encontró esa página" in text(r)
    r = post(client, "/caja/abrir", {"amount": "abc"})
    assert "monto" in text(r).lower()
