from flask import Blueprint

bp = Blueprint("main", __name__)

from . import home, sales_ui, inventory_ui, reports_ui, system_ui  # noqa: E402,F401
