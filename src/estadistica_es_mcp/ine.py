import math
import re

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError

from . import freshness, http
from .receipt import ErrorBody, Observation, Receipt, SerieResult, canonical_sha256

BASE = "https://servicios.ine.es/wstempus/js/ES"
BASE_CACHE = "https://servicios.ine.es/wstempus/jsCache/ES"  # SERIES_TABLA redirige aquí (D-14)
MAX_SERIES = 10
MAX_VARIABLES = 20
STATUS_RANK = {"vigente": 0, "desactualizada": 1, "discontinuada": 2}  # D-14

MALFORMED = "respuesta del INE con formato inesperado"


COD_RE = r"[A-Za-z0-9]{1,30}"


def fail(code: str, message: str, allowed: set[str] | None = None) -> ToolError:
    # allowed viene del INE: texto-dato recortado y acotado (D-14, A3/RN-09)
    lst = None if allowed is None else sorted({a.strip()[:100] for a in allowed})[:200]
    return ToolError(ErrorBody(code=code, message=message, allowed=lst).model_dump_json(exclude_none=True))


def datos_url(cod: str, n: int) -> str:
    return f"{BASE}/DATOS_SERIE/{cod}?nult={n}"


def _pos_int(v) -> bool:
    return type(v) is int and v > 0


async def fetch_rows(cod: str, ultimos: int) -> tuple:
    """(url, rows, label, etag, last_modified, retrieved_at, meta). Compartido por ine_serie y verify (D-16).
    Lanza ToolError tipado; deja pasar http.UpstreamError (el llamador decide)."""
    if not re.fullmatch(COD_RE, cod):  # A4: antes de construir la URL
        raise fail("INVALID_ARGUMENT", "código de serie inválido")
    if not 1 <= ultimos <= 120:
        raise fail("INVALID_ARGUMENT", "ultimos debe estar entre 1 y 120")
    cod = cod.upper()
    url = datos_url(cod, ultimos)
    meta, *_ = await http.get_json(f"{BASE}/SERIE/{cod}")
    if not meta:
        raise fail("NOT_FOUND", f"la serie {cod} no existe")
    if not isinstance(meta, dict):
        raise fail("UPSTREAM", MALFORMED)
    if meta.get("FK_Periodicidad") != 1:
        raise fail("INVALID_ARGUMENT", "periodicidad no soportada aún")
    if meta.get("FK_Escala") != 1:
        raise fail("INVALID_ARGUMENT", "escala no soportada aún")
    body, etag, last_modified, retrieved_at = await http.get_json(url)
    if body and not (isinstance(body, dict) and isinstance(body.get("Data", []), list)
                     and all(isinstance(d, dict) for d in body.get("Data", []))):
        raise fail("UPSTREAM", MALFORMED)
    if not body or not body.get("Data"):
        raise fail("NOT_FOUND", f"la serie {cod} no tiene datos")
    if body.get("FK_Escala") != 1:
        raise fail("INVALID_ARGUMENT", "escala no soportada aún")
    if any(d.get("Secreto") for d in body["Data"]):
        raise fail("CONFIDENTIAL", f"la serie {cod} contiene valores protegidos por secreto estadístico")
    try:
        rows = []
        unit = body["FK_Unidad"]
        if not _pos_int(unit):  # untrusted-input.md 1: tipar todo campo usado antes de construir filas
            raise ValueError("FK_Unidad")
        for d in body["Data"]:
            anyo, per, val, tipo = d["Anyo"], d["FK_Periodo"], d["Valor"], d["FK_TipoDato"]
            if not (type(anyo) is int and 1000 <= anyo <= 9999 and type(per) is int and _pos_int(tipo)
                    and type(val) in (int, float)):
                raise ValueError("fila con tipos inesperados")
            if not 1 <= per <= 12:
                raise fail("INVALID_ARGUMENT", "periodicidad no soportada aún")
            if not math.isfinite(val):
                raise ValueError("valor no finito")
            rows.append({"series": cod, "period": f"{anyo}-{per:02d}",
                         "value": float(val), "unit": str(unit), "data_type": str(tipo)})
        label = body["Nombre"].strip()[:200]
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):  # OverflowError: int JSON enorme
        raise fail("UPSTREAM", MALFORMED) from None
    rows.sort(key=lambda r: r["period"])
    return url, rows, label, etag, last_modified, retrieved_at, meta


async def ine_serie(cod: str, ultimos: int = 12) -> SerieResult:
    try:
        url, rows, label, etag, last_modified, retrieved_at, meta = await fetch_rows(cod, ultimos)
    except http.UpstreamError as e:
        raise fail("UPSTREAM", str(e)) from None
    op, pub = meta.get("FK_Operacion"), meta.get("FK_Publicacion")
    if not all(type(v) is int and v > 0 for v in (op, pub)):  # A4: antes de construir las URLs
        raise fail("UPSTREAM", MALFORMED)
    try:  # D-12: si la frescura no se puede evaluar, falla toda la llamada
        clasifs, *_ = await http.get_json(f"{BASE}/CLASIFICACIONES_OPERACION/{op}")
        cal, *_ = await http.get_json(f"{BASE}/PUBLICACIONFECHA_PUBLICACION/{pub}")
        fresh = freshness.evaluate(last_period=rows[-1]["period"], clasificacion=meta.get("FK_Clasificacion"),
                                   clasificaciones=clasifs, calendario=cal)
    except http.UpstreamError as e:
        raise fail("UPSTREAM", str(e)) from None
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, OSError):
        raise fail("UPSTREAM", MALFORMED) from None
    receipt = Receipt(source="INE", url=url, retrieved_at=retrieved_at,
                      sha256=canonical_sha256(rows), etag=etag, last_modified=last_modified)
    try:
        obs = [Observation(label=label, receipt=receipt, **r) for r in rows]
    except ValidationError:  # última defensa: nada sin tipar hacia el cliente
        raise fail("UPSTREAM", MALFORMED) from None
    return SerieResult(observations=obs, freshness=fresh)


def _norm(s: str) -> str:
    return s.strip().casefold()


async def ine_tabla(tabla: str, filtros: dict[str, str], ultimos: int = 12) -> SerieResult:
    if not re.fullmatch(r"[0-9]{1,10}", tabla):  # A4: antes de construir la URL
        raise fail("INVALID_ARGUMENT", "identificador de tabla inválido")
    if not 1 <= ultimos <= 120:
        raise fail("INVALID_ARGUMENT", "ultimos debe estar entre 1 y 120")
    if len(filtros) > MAX_SERIES or any(len(k) > 100 or len(v) > 100 for k, v in filtros.items()):
        raise fail("INVALID_ARGUMENT", "filtros: máximo 10 filtros, de hasta 100 caracteres")
    wanted = {_norm(k): _norm(v) for k, v in filtros.items()}
    if len(wanted) != len(filtros):
        raise fail("INVALID_ARGUMENT", "filtros repetidos para la misma variable")
    try:
        try:
            series, *_ = await http.get_json(f"{BASE_CACHE}/SERIES_TABLA/{tabla}?tip=M")
        except http.UpstreamError as e:
            if e.status == 404:  # solo este endpoint significa "tabla inexistente"
                raise fail("NOT_FOUND", f"la tabla {tabla} no existe") from None
            raise
        if not series:
            raise fail("NOT_FOUND", f"la tabla {tabla} no existe")
        # valida todo el metadato antes de construir ninguna URL con él (A4)
        ok = isinstance(series, list) and all(
            isinstance(s, dict) and isinstance(s.get("COD"), str) and re.fullmatch(COD_RE, s["COD"])
            and isinstance(s.get("MetaData"), list)
            and all(isinstance(m, dict) and type(m.get("FK_Variable")) is int and m["FK_Variable"] > 0
                    and isinstance(m.get("Nombre"), str) for m in s["MetaData"])
            for s in series)
        fks = sorted({m["FK_Variable"] for s in series for m in s["MetaData"]}) if ok else []
        if not ok or len(fks) > MAX_VARIABLES:
            raise fail("UPSTREAM", MALFORMED)
        names: dict[int, str] = {}
        for fk in fks:
            var, *_ = await http.get_json(f"{BASE}/VARIABLE/{fk}")
            if not (isinstance(var, dict) and isinstance(var.get("Nombre"), str)):
                raise fail("UPSTREAM", MALFORMED)
            names[fk] = var["Nombre"]
    except http.UpstreamError as e:
        raise fail("UPSTREAM", str(e)) from None
    rows = [({_norm(names[m["FK_Variable"]]): _norm(m["Nombre"]) for m in s["MetaData"]}, s["COD"]) for s in series]
    for k, v in wanted.items():
        if not any(k in have for have, _ in rows):
            raise fail("INVALID_ARGUMENT", "variable desconocida; ver allowed", set(names.values()))
        if not any(have.get(k) == v for have, _ in rows):
            raise fail("INVALID_ARGUMENT", "valor desconocido para la variable; ver allowed",
                       {m["Nombre"] for s in series for m in s["MetaData"] if _norm(names[m["FK_Variable"]]) == k})
    cods = [cod for have, cod in rows if all(have.get(k) == v for k, v in wanted.items())]
    cods = list(dict.fromkeys(cods))
    if not cods:
        raise fail("NOT_FOUND", "ninguna serie de la tabla cumple los filtros")
    if len(cods) > MAX_SERIES:
        raise fail("INVALID_ARGUMENT", f"los filtros dejan más de {MAX_SERIES} series; afínalos")
    results = [await ine_serie(cod, ultimos) for cod in cods]
    worst = min((r.freshness for r in results), key=lambda f: (-STATUS_RANK[f.status], f.last_period))
    return SerieResult(observations=[o for r in results for o in r.observations], freshness=worst)
