"""Fechas y horas. Se guarda en UTC (texto ISO) y se muestra en America/Costa_Rica."""
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    CR_TZ = ZoneInfo("America/Costa_Rica")
except Exception:  # Costa Rica no tiene horario de verano: UTC-6 fijo
    CR_TZ = timezone(timedelta(hours=-6), "America/Costa_Rica")

_ISO = "%Y-%m-%dT%H:%M:%SZ"
_fake_now = None  # solo para pruebas


def set_fake_now(dt):
    global _fake_now
    _fake_now = dt


def advance(seconds):
    global _fake_now
    _fake_now = _fake_now + timedelta(seconds=seconds)


def now_utc():
    if _fake_now is not None:
        return _fake_now
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_iso(dt):
    return dt.astimezone(timezone.utc).strftime(_ISO)


def now_iso():
    return to_iso(now_utc())


def parse_iso(text):
    return datetime.strptime(text, _ISO).replace(tzinfo=timezone.utc)


def to_local(text):
    return parse_iso(text).astimezone(CR_TZ)


def local_date(text):
    return to_local(text).strftime("%Y-%m-%d")


def format_local(text, with_time=True):
    d = to_local(text)
    out = d.strftime("%d/%m/%Y")
    if with_time:
        h12 = d.hour % 12 or 12
        out += f" {h12}:{d.minute:02d} {'a. m.' if d.hour < 12 else 'p. m.'}"
    return out


def today_local():
    return now_utc().astimezone(CR_TZ).strftime("%Y-%m-%d")


def local_day_range(date_str):
    """[inicio, fin) en UTC del día local indicado (AAAA-MM-DD)."""
    start = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=CR_TZ)
    return to_iso(start), to_iso(start + timedelta(days=1))
