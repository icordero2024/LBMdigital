import pytest

from app.errors import ValidationError
from app.services import money as m


def test_format_colones():
    assert m.format_colones(3500) == "₡3\u00a0500"
    assert m.format_colones(-500) == "-₡500"
    assert m.format_colones(0) == "₡0"
    assert m.format_colones(1234567) == "₡1\u00a0234\u00a0567"


@pytest.mark.parametrize("text,expected", [
    ("3500", 3500), ("₡3 500", 3500), ("3.500", 3500), ("3,500", 3500),
    ("1 234 567", 1234567), ("100.00", 100), ("  75 ", 75),
])
def test_parse_colones_ok(text, expected):
    assert m.parse_colones(text) == expected


@pytest.mark.parametrize("text", ["", "abc", "-5", "12,50", "0", "1.5", "99999999999"])
def test_parse_colones_errors(text):
    with pytest.raises(ValidationError):
        m.parse_colones(text)


def test_parse_quantity():
    assert m.parse_quantity("2") == 2000
    assert m.parse_quantity("2,5", allow_decimal=True) == 2500
    assert m.parse_quantity("0.001", allow_decimal=True) == 1
    assert m.parse_quantity("1,500", allow_decimal=True) == 1500
    assert m.parse_quantity("3,0") == 3000          # ceros decimales se aceptan en unidades


@pytest.mark.parametrize("text,dec", [("1,5", False), ("0.0001", True), ("0", True), ("-1", True), ("x", True), ("", True)])
def test_parse_quantity_errors(text, dec):
    with pytest.raises(ValidationError):
        m.parse_quantity(text, allow_decimal=dec)


def test_parse_stock_allows_zero_and_negative():
    assert m.parse_stock("0") == 0
    assert m.parse_stock("-3") == -3000
    assert m.parse_stock("-1,25", allow_decimal=True) == -1250


def test_format_quantity():
    assert m.format_quantity(3000) == "3"
    assert m.format_quantity(2500, "m") == "2,5 m"
    assert m.format_quantity(1) == "0,001"
    assert m.format_quantity(-1500, "kg") == "-1,5 kg"


@pytest.mark.parametrize("price,qty,expected", [
    (999, 1, 1),        # 0,001 × 999 = 0,999 -> 1
    (1200, 2500, 3000),  # 2,5 × 1200
    (1000, 333, 333),   # 0,333 × 1000
    (1, 500, 1),        # 0,5 -> half up -> 1
    (1, 499, 0),        # 0,499 -> 0
    (3, 1500, 5),       # 4,5 -> 5
    (3500, 1000, 3500),
    (150, 3000, 450),
])
def test_line_subtotal_half_up(price, qty, expected):
    assert m.line_subtotal(price, qty) == expected


def test_change_due():
    assert m.change_due(3500, 5000) == 1500
    assert m.change_due(3500, 3500) == 0
    with pytest.raises(ValidationError) as e:
        m.change_due(3500, 3000)
    assert "₡500" in e.value.message
