"""Regla de frescura (D-12): calendario oficial del INE + bases de la operación."""
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .receipt import Freshness

MADRID = ZoneInfo("Europe/Madrid")


def today() -> date:  # parcheable en tests
    return datetime.now(MADRID).date()


def _int(v) -> int:
    if type(v) is not int:
        raise ValueError
    return v


def _day(ms) -> date:
    return datetime.fromtimestamp(_int(ms) / 1000, MADRID).date()


def evaluate(*, last_period: str, clasificacion, clasificaciones, calendario) -> Freshness:
    """D-12. Lanza ValueError si cualquier entrada está mal formada (el llamador lo traduce a UPSTREAM)."""
    hoy = today()
    if not (isinstance(clasificaciones, list) and clasificaciones and isinstance(calendario, list) and calendario):
        raise ValueError
    bases = {}  # Id -> fecha de inicio, solo clasificaciones "Base AAAA"
    for c in clasificaciones:
        if not isinstance(c, dict) or not isinstance(c.get("Nombre"), str):
            raise ValueError
        _int(c.get("Id"))
        d = _day(c.get("Fecha"))
        if re.match(r"Base \d{4}", c["Nombre"]):
            bases[c["Id"]] = d
    if clasificacion is not None:
        _int(clasificacion)
    discontinuada = clasificacion in bases and any(d > bases[clasificacion] and d < hoy for d in bases.values())
    esperado = None
    for e in calendario:
        if not isinstance(e, dict) or not isinstance(e.get("Nombre"), str):
            raise ValueError
        k = (_int(e.get("Anyo")), _int(e.get("FK_Periodo")))
        fecha = _day(e.get("Fecha"))  # se valida también en filas "Avance" (D-12)
        # shortcut: "Avance" detectado tras el primer ". " del Nombre; usar un campo estructurado si el INE lo expone
        if not e["Nombre"].split(". ", 1)[-1].startswith("Avance") and fecha < hoy:
            esperado = max(esperado or k, k)
    if esperado is None:
        raise ValueError
    y, m = last_period.split("-")
    status = "discontinuada" if discontinuada else "vigente" if (int(y), int(m)) >= esperado else "desactualizada"
    return Freshness(last_period=last_period, periodicity="M", status=status, successor_hint=None)
