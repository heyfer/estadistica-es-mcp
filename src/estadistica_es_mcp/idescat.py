"""Tablas de Idescat (API Taules v2, JSON-stat 2.0) con recibo de procedencia en cada cifra.

La API ignora en silencio los filtros con códigos inexistentes y devuelve la tabla sin filtrar, así que
cada filtro se comprueba contra la respuesta antes de emitir ninguna cifra.
"""
import math
import re

from pydantic import ValidationError

from . import http
from .ine import fail
from .receipt import IDESCAT_FIELDS, IdescatObservation, IdescatReceipt, IdescatResult, canonical_sha256

BASE = "https://api.idescat.cat/taules/v2"
ID_RE = r"[A-Za-z0-9_]{1,20}"  # estadística, nodo, tabla, división territorial
CODE_RE = r"[A-Za-z0-9_-]{1,30}"  # identificadores de dimensión y códigos de categoría
MAX_FILTERS = 10
MAX_OBS = 200
MAX_ULTIMOS = 120

MALFORMED = "respuesta de Idescat con formato inesperado"


def datos_url(est: str, nodo: str, tabla: str, geo: str, filtros: dict[str, str], ultimos: int) -> str:
    """URL canónica: lang=es, filtros por orden alfabético de dimensión y _LAST_. Solo con argumentos ya validados."""
    q = [("lang", "es"), *sorted(filtros.items()), ("_LAST_", str(ultimos))]
    return f"{BASE}/{est}/{nodo}/{tabla}/{geo}/data?" + "&".join(f"{k}={v}" for k, v in q)


def check_args(est: str, nodo: str, tabla: str, geo: str, filtros: dict[str, str], ultimos: int) -> None:
    if not all(isinstance(x, str) and re.fullmatch(ID_RE, x, re.ASCII) for x in (est, nodo, tabla, geo)):
        raise fail("INVALID_ARGUMENT", "estadística, nodo, tabla o división territorial inválidos")
    if type(ultimos) is not int or not 1 <= ultimos <= MAX_ULTIMOS:
        raise fail("INVALID_ARGUMENT", f"ultimos debe estar entre 1 y {MAX_ULTIMOS}")
    if len(filtros) > MAX_FILTERS or not all(
            isinstance(k, str) and isinstance(v, str) and re.fullmatch(CODE_RE, k, re.ASCII)
            and re.fullmatch(CODE_RE, v, re.ASCII) and not k.startswith("_") and k != "lang"
            for k, v in filtros.items()):
        raise fail("INVALID_ARGUMENT", "filtros: hasta 10 pares {dimensión: código}, un solo código por dimensión")


def _cell(container, i: int, default=None):
    """`value` y `status` de JSON-stat: lista, objeto indexado por posición o (status) cadena única."""
    if isinstance(container, list):
        return container[i] if i < len(container) else default
    if isinstance(container, dict):
        return container.get(str(i), default)
    return container if isinstance(container, str) else default


def _text(v, n: int = 200) -> str:
    return v.strip()[:n] if isinstance(v, str) else ""


def parse(body, filtros: dict[str, str]) -> tuple[list[dict], dict]:
    """(filas normalizadas, info). Lanza ToolError; todo campo de Idescat se tipa antes de usarse."""
    if not (isinstance(body, dict) and body.get("class") == "dataset"):
        raise fail("UPSTREAM", MALFORMED)
    try:
        ids, size, dims, role = body["id"], body["size"], body["dimension"], body.get("role") or {}
        if not (isinstance(ids, list) and isinstance(size, list) and len(ids) == len(size) and isinstance(dims, dict)
                and all(isinstance(d, str) and re.fullmatch(CODE_RE, d, re.ASCII) and d in dims for d in ids)
                and all(type(s) is int and 0 <= s for s in size)):
            raise ValueError("estructura")
        time = role.get("time") or []
        if not (isinstance(time, list) and len(time) == 1 and time[0] in ids):
            raise ValueError("sin dimensión temporal única")
        time = time[0]
        metric = role.get("metric") or []
        metric = metric[0] if isinstance(metric, list) and len(metric) == 1 and metric[0] in ids else None
        cats: dict[str, list[str]] = {}
        labels: dict[str, dict] = {}
        for d, s in zip(ids, size):
            cat = dims[d]["category"]
            idx = cat["index"]
            if isinstance(idx, dict):  # forma objeto {código: posición}
                idx = sorted(idx, key=lambda k: idx[k])
            if not (isinstance(idx, list) and len(idx) == s
                    and all(isinstance(c, str) and re.fullmatch(CODE_RE, c, re.ASCII) for c in idx)):
                raise ValueError("categorías")
            cats[d] = idx
            labels[d] = cat.get("label") if isinstance(cat.get("label"), dict) else {}
    except (KeyError, TypeError, ValueError, AttributeError):
        raise fail("UPSTREAM", MALFORMED) from None
    # La API ignora en silencio filtros desconocidos: comprobar que cada uno se aplicó de verdad.
    for k, v in filtros.items():
        if k not in cats or k == time:
            raise fail("INVALID_ARGUMENT", "dimensión desconocida o temporal; ver allowed",
                        {d for d in ids if d != time})
        if cats[k] != [v]:
            raise fail("INVALID_ARGUMENT", f"código desconocido para {k}; ver allowed",
                        {f"{c} ({_text(labels[k].get(c), 80)})" for c in cats[k]})
    total = math.prod(size)
    if total > MAX_OBS * 5:
        raise fail("INVALID_ARGUMENT", f"la consulta devuelve demasiadas celdas ({total}); añade filtros")
    values, status = body.get("value"), body.get("status")
    if not isinstance(values, (list, dict)) or (isinstance(values, list) and len(values) != total):
        raise fail("UPSTREAM", MALFORMED)
    strides = [math.prod(size[i + 1:]) for i in range(len(size))]
    rows = []
    for i in range(total):
        pos = {d: (i // st) % s for d, st, s in zip(ids, strides, size)}
        val = _cell(values, i)
        if val is None:  # dato no disponible: no hay cifra que certificar
            continue
        if type(val) not in (int, float) or not math.isfinite(val):
            raise fail("UPSTREAM", MALFORMED)
        st = _cell(status, i)
        rest = [d for d in ids if d != time]
        rows.append({
            "series": ";".join(f"{d}={cats[d][pos[d]]}" for d in rest),
            "period": cats[time][pos[time]],
            "value": float(val),
            "unit": cats[metric][pos[metric]] if metric else None,
            "status": _text(st, 20) or None,
            "label": " · ".join(_text(labels[d].get(cats[d][pos[d]]), 80) or cats[d][pos[d]] for d in rest),
        })
    if len(rows) > MAX_OBS:
        raise fail("INVALID_ARGUMENT", f"los filtros dejan más de {MAX_OBS} cifras; afínalos o reduce ultimos")
    rows.sort(key=lambda r: (r["series"], r["period"]))
    updated = body.get("updated")
    info = {"table": _text(body.get("label")), "source": _text(body.get("source"), 300) or None,
            "updated": updated if isinstance(updated, str) and re.fullmatch(r"[0-9T:+.Z-]{4,40}", updated) else None}
    return rows, info


async def fetch_rows(est: str, nodo: str, tabla: str, geo: str, filtros: dict[str, str], ultimos: int) -> tuple:
    """(url, rows, info, retrieved_at). Compartido por idescat_tabla y verify; deja pasar UpstreamError salvo 400/404/416."""
    check_args(est, nodo, tabla, geo, filtros, ultimos)
    url = datos_url(est, nodo, tabla, geo, filtros, ultimos)
    try:
        body, _, _, retrieved_at = await http.get_json(url)
    except http.UpstreamError as e:
        if e.status in (400, 404):
            raise fail("NOT_FOUND", "estadística, nodo, tabla o división territorial inexistentes") from None
        if e.status == 416:
            raise fail("INVALID_ARGUMENT", "la consulta supera las 20.000 celdas de Idescat; añade filtros") from None
        raise
    rows, info = parse(body, filtros)
    if not rows:
        raise fail("NOT_FOUND", "la consulta no devuelve ninguna cifra")
    return url, rows, info, retrieved_at


async def idescat_tabla(estadistica: str, nodo: str, tabla: str, geo: str, filtros: dict[str, str],
                        ultimos: int = 3) -> IdescatResult:
    try:
        url, rows, info, retrieved_at = await fetch_rows(estadistica, nodo, tabla, geo, filtros, ultimos)
    except http.UpstreamError as e:
        raise fail("UPSTREAM", str(e)) from None
    receipt = IdescatReceipt(source="Idescat", url=url, retrieved_at=retrieved_at,
                             sha256=canonical_sha256(rows, IDESCAT_FIELDS), updated=info["updated"])
    try:
        obs = [IdescatObservation(receipt=receipt, **r) for r in rows]
    except ValidationError:  # última defensa: nada sin tipar hacia el cliente
        raise fail("UPSTREAM", MALFORMED) from None
    return IdescatResult(table=info["table"], source=info["source"], updated=info["updated"], observations=obs)
