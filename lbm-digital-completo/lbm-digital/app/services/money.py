"""Dinero (colones enteros) y cantidades (enteros en milésimas). Sin flotantes."""
import re

from ..errors import ValidationError

NBSP = "\u00a0"
MAX_COLONES = 999_999_999
MAX_QTY_MILLI = 1_000_000 * 1000


def format_colones(amount):
    amount = int(amount)
    sign = "-" if amount < 0 else ""
    return f"{sign}₡{abs(amount):,}".replace(",", NBSP)


def parse_colones(text, *, allow_zero=False):
    s = str(text).strip().replace("₡", "")
    s = re.sub(r"[\s\u00a0\u202f]+", "", s)
    if not s:
        raise ValidationError("Escriba un monto.")
    if s.startswith("-"):
        raise ValidationError("El monto no puede ser negativo.")
    if re.fullmatch(r"\d+(?:[.,]0{1,2})?", s):
        value = int(re.split(r"[.,]", s)[0])
    elif re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):
        value = int(re.sub(r"[.,]", "", s))
    else:
        raise ValidationError("El monto no es válido. Use solo números enteros, por ejemplo 3500.")
    if value > MAX_COLONES:
        raise ValidationError("El monto es demasiado grande.")
    if value == 0 and not allow_zero:
        raise ValidationError("El monto debe ser mayor que cero.")
    return value


def _parse_qty(text, *, allow_decimal, allow_zero, allow_negative):
    s = re.sub(r"[\s\u00a0]+", "", str(text))
    if not s:
        raise ValidationError("Escriba una cantidad.")
    negative = s.startswith("-")
    if negative:
        if not allow_negative:
            raise ValidationError("La cantidad no puede ser negativa.")
        s = s[1:]
    if not re.fullmatch(r"\d+(?:[.,]\d+)?", s):
        raise ValidationError("La cantidad no es válida.")
    whole, _, frac = s.replace(",", ".").partition(".")
    significant = frac.rstrip("0")
    if significant and not allow_decimal:
        raise ValidationError("Este artículo se vende por unidad: la cantidad debe ser un número entero.")
    if len(significant) > 3:
        raise ValidationError("Use como máximo 3 decimales.")
    milli = int(whole) * 1000 + int((significant + "000")[:3])
    if milli == 0 and not allow_zero:
        raise ValidationError("La cantidad debe ser mayor que cero.")
    if milli > MAX_QTY_MILLI:
        raise ValidationError("La cantidad es demasiado grande.")
    return -milli if negative else milli


def parse_quantity(text, *, allow_decimal=False):
    """Cantidad de venta: mayor que cero. Acepta coma o punto decimal."""
    return _parse_qty(text, allow_decimal=allow_decimal, allow_zero=False, allow_negative=False)


def parse_stock(text, *, allow_decimal=False):
    """Existencias: puede ser cero o negativa."""
    return _parse_qty(text, allow_decimal=allow_decimal, allow_zero=True, allow_negative=True)


def format_quantity(milli, unit_label=None):
    milli = int(milli)
    sign = "-" if milli < 0 else ""
    whole, frac = divmod(abs(milli), 1000)
    txt = f"{sign}{whole}"
    if frac:
        txt += "," + f"{frac:03d}".rstrip("0")
    if unit_label:
        txt += f" {unit_label}"
    return txt


def line_subtotal(unit_price, quantity_milli):
    """Precio × cantidad, redondeado half-up UNA vez por línea. Coincide con el CHECK de SQLite."""
    if int(unit_price) < 0 or int(quantity_milli) <= 0:
        raise ValidationError("Precio o cantidad no válidos.")
    return (int(unit_price) * int(quantity_milli) + 500) // 1000


def change_due(total, received):
    if received < total:
        raise ValidationError(
            f"El dinero recibido no alcanza. Faltan {format_colones(total - received)}.",
            code="efectivo_insuficiente",
        )
    return received - total
