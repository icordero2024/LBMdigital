"""Aplicación web local (Flask). Solo atiende en 127.0.0.1."""
import logging
import secrets
from logging.handlers import RotatingFileHandler
from urllib.parse import urlparse

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request

from . import clock, config, db
from .errors import LBMError
from .services import cash, money, security

ALLOWED_HOSTS = ("127.0.0.1", "localhost")


def get_conn():
    if "conn" not in g:
        g.conn = db.connect(config.db_path())
    return g.conn


def check_pin():
    """Verifica el PIN del formulario ANTES de abrir transacciones de la operación."""
    security.verify_pin(get_conn(), (request.form.get("pin") or "").strip())


def _secret_key():
    f = config.data_dir() / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip()


def create_app():
    config.ensure_dirs()
    handler = RotatingFileHandler(config.logs_dir() / "lbm.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    boot = db.open_database(config.db_path())
    boot.close()

    app = Flask(__name__)
    app.secret_key = _secret_key()
    app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
    app.jinja_env.filters.update(
        colones=money.format_colones,
        qty=lambda m, unit=None: money.format_quantity(m, unit),
        fdt=lambda s: clock.format_local(s) if s else "—",
        fdate=lambda s: clock.format_local(s, with_time=False) if s else "—",
        ftime=lambda s: clock.format_local(s).split(" ", 1)[1] if s else "—",
    )

    @app.before_request
    def guard():
        if request.host.split(":")[0] not in ALLOWED_HOSTS:
            abort(400)
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin and urlparse(origin).netloc != request.host:
                abort(403)

    @app.teardown_appcontext
    def close_conn(_exc):
        c = g.pop("conn", None)
        if c is not None:
            c.close()

    @app.context_processor
    def inject():
        try:
            sess = cash.get_open_session(get_conn())
        except Exception:
            sess = None
        return {"cash_session": sess, "app_name": config.APP_NAME, "fiscal_notice": config.FISCAL_NOTICE}

    @app.errorhandler(LBMError)
    def on_lbm_error(e):
        if request.path.startswith("/api/"):
            return jsonify({"error": e.message, "code": e.code}), 400
        if request.method == "POST":
            flash(e.message, "error")
            return redirect(request.referrer or "/")
        return render_template("error.html", message=e.message), 400

    @app.errorhandler(404)
    def on_404(_e):
        if request.path.startswith("/api/"):
            return jsonify({"error": "No encontrado."}), 404
        return render_template("error.html", message="No se encontró esa página."), 404

    @app.errorhandler(Exception)
    def on_crash(e):
        if hasattr(e, "code") and isinstance(getattr(e, "code"), int):  # errores HTTP de Flask
            return e
        logging.getLogger("lbm").exception("Error inesperado en %s", request.path)
        msg = ("Algo salió mal. No se perdió ninguna venta que ya estuviera registrada. "
               "Intente de nuevo; si el problema sigue, avise a quien le da soporte (el detalle quedó en el registro).")
        if request.path.startswith("/api/"):
            return jsonify({"error": msg}), 500
        return render_template("error.html", message=msg), 500

    from .routes import bp
    app.register_blueprint(bp)
    return app
