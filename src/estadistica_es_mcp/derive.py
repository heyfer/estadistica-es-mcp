import math
import re
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel

from . import ine
from .receipt import Observation, Receipt

CHECKED = ("series", "period", "value", "unit", "data_type")


class Variacion(BaseModel):
    absoluta: float
    porcentual: float
    unit: str
    data_types: list[str | None]
    receipts: list[Receipt]


async def _verified(o: Observation) -> Observation:
    """D-15: la observación recibida debe ser idéntica a la de la fuente (URL solo analizada, A4)."""
    m = re.fullmatch(re.escape(ine.BASE) + r"/DATOS_SERIE/([A-Z0-9]{1,30})\?nult=([0-9]{1,3})", o.receipt.url)
    if not m or m[1] != o.series:
        raise ine.fail("INVALID_ARGUMENT", "recibo no reproducible")
    res = await ine.ine_serie(o.series, int(m[2]))
    src = next((s for s in res.observations if s.period == o.period), None)
    if src is None or any(getattr(src, k) != getattr(o, k) for k in CHECKED):
        raise ine.fail("INVALID_ARGUMENT", "la observación no coincide con la fuente; vuelve a pedirla con ine_serie")
    return src


async def variacion(a: Observation, b: Observation) -> Variacion:
    if a.unit != b.unit:
        raise ine.fail("INVALID_ARGUMENT", "unidades distintas")
    sa, sb = await _verified(a), await _verified(b)
    # shortcut: repr(float) como fuente decimal; cambiar si Observation.value pasa a str/Decimal
    va, vb = Decimal(repr(sa.value)), Decimal(repr(sb.value))
    if va == 0:
        raise ine.fail("INVALID_ARGUMENT", "la variación porcentual no está definida con base 0")
    pct = ((vb - va) / va * 100).quantize(Decimal("0.001"), ROUND_HALF_UP)
    if not (math.isfinite(float(vb - va)) and math.isfinite(float(pct))):
        raise ine.fail("UPSTREAM", ine.MALFORMED)
    return Variacion(absoluta=float(vb - va), porcentual=float(pct), unit=sa.unit,
                     data_types=[sa.data_type, sb.data_type], receipts=[sa.receipt, sb.receipt])
