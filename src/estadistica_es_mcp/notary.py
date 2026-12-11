"""Notario de cifras: verifica respuestas de los MCP oficiales del INE y de Idescat.

`verify` acepta, además de los recibos propios, la salida de:

- `ine_select_multiple_table_data` del MCP oficial del INE (github.com/es-ine/mcp),
  con o sin el bloque `receipt` (si falta, la URL se reconstruye desde `table_id`,
  `applied_filters` y `applied_period`, y se marca como reconstruida);
- `get_table_data` del MCP oficial de Idescat (api.idescat.cat/mcp): un dataset
  JSON-stat cuyo `href` es la URL exacta de la API de tablas v2.

Vuelve a pedir los datos a la fuente y compara celda a celda. Todo lo que llega en el
fichero es no confiable: solo se piden URLs de servicios.ine.es y api.idescat.cat que
encajan con un patrón estricto, y nada del texto remoto acaba en los mensajes.
"""
import asyncio
import hashlib
import itertools
import json
import math
import re
from typing import Any

import httpx
import rfc8785

from . import http

RESULTS = ("MATCH", "REVISED", "GONE", "ERROR", "INVALID")  # de menor a mayor gravedad
CODES = {"MATCH": 0, "REVISED": 1, "GONE": 2, "INVALID": 3, "ERROR": 4}
MAX_ITEMS = 20  # el MCP del INE admite 20 tablas por llamada
MAX_CELLS = 200_000  # Idescat limita a 20 000 datos por llamada; margen amplio pero acotado

_Q = r"[A-Za-z0-9_%.:=&,+-]{0,2000}"
INE_URL_RE = re.compile(rf"https://servicios\.ine\.es/wstempus/js/ES/DATOS_TABLA/([0-9]{{1,10}})\?{_Q}", re.ASCII)
IDESCAT_URL_RE = re.compile(
    rf"https://api\.idescat\.cat/taules/v2/[a-z0-9]{{1,20}}/[0-9]{{1,10}}/[0-9]{{1,10}}/[a-z]{{1,10}}/data(?:\?{_Q})?",
    re.ASCII)
TABLE_RE = re.compile(r"[0-9]{1,10}", re.ASCII)
TV_RE = re.compile(r"[0-9]{1,10}:[0-9]{1,12}", re.ASCII)
NULT_RE = re.compile(r".*\(nult=([0-9]{1,3})\).*|.*nult=([0-9]{1,3}) applied.*", re.ASCII | re.DOTALL)
DATE_RE = re.compile(r"date=([0-9]{8}(?::(?:[0-9]{8})?)?(?:,[0-9]{8}(?::(?:[0-9]{8})?)?)*)", re.ASCII)
INE_FIELDS = ("Valor", "Secreto", "FK_TipoDato", "T3_TipoDato", "TipoDato")
SHA_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)


class Invalid(ValueError):
    """El documento no tiene la forma esperada o no es confiable."""


def jcs_sha256(body: Any) -> str:
    return hashlib.sha256(rfc8785.dumps(body)).hexdigest()


def unwrap(doc: Any) -> Any:
    """Saca el resultado de un CallToolResult de MCP (structuredContent o un único texto JSON)."""
    if not isinstance(doc, dict):
        return doc
    if isinstance(doc.get("structuredContent"), dict):
        return doc["structuredContent"]
    content = doc.get("content")
    if isinstance(content, list) and not ({"class", "results", "table_id"} & doc.keys()):
        texts = [c.get("text") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        if len(texts) == 1 and isinstance(texts[0], str):
            return json.loads(texts[0], parse_constant=_reject)
    return doc


def _reject(c: str):
    raise ValueError(f"constante JSON no permitida: {c}")


def kind(doc: Any) -> str | None:
    if isinstance(doc, dict) and doc.get("class") == "dataset":
        return "idescat-mcp"
    if isinstance(doc, dict) and ("table_id" in doc or isinstance(doc.get("results"), list)):
        return "ine-mcp"
    return None


# --------------------------------------------------------------------------- INE


def _ine_items(doc: dict) -> list[dict]:
    if "table_id" in doc:
        items = [doc]
    else:
        items = doc["results"]
    if not items or len(items) > MAX_ITEMS or not all(isinstance(i, dict) for i in items):
        raise Invalid("lista de resultados vacía o demasiado larga")
    items = [i for i in items if "error" not in i]  # las peticiones bloqueadas no tienen cifras
    if not items:
        raise Invalid("ningún resultado con datos")
    return items


def _ine_target(item: dict) -> tuple[str, bool]:
    """(URL a consultar, ¿reconstruida?) de un resultado del MCP del INE."""
    table = item.get("table_id")
    if not isinstance(table, str) or not TABLE_RE.fullmatch(table):
        raise Invalid("table_id no válido")
    receipt = item.get("receipt")
    if receipt is not None:
        url = receipt.get("api_url") if isinstance(receipt, dict) else None
        m = INE_URL_RE.fullmatch(url) if isinstance(url, str) else None
        if not m or m[1] != table:
            raise Invalid("api_url del recibo no confiable")
        return url, False
    tv = item.get("applied_filters")
    period = item.get("applied_period")
    if (not isinstance(tv, list) or not tv or len(tv) > 50
            or not all(isinstance(t, str) and TV_RE.fullmatch(t) for t in tv) or not isinstance(period, str)):
        raise Invalid("filtros o periodo no válidos")
    params = [("tv", t) for t in tv]
    if m := NULT_RE.fullmatch(period):
        params.append(("nult", m[1] or m[2]))
    elif m := DATE_RE.fullmatch(period):
        params.append(("date", m[1]))
    else:
        raise Invalid("periodo no reconocido")
    params += [("det", "2"), ("tip", "A")]  # valores por defecto del MCP del INE
    url = str(httpx.URL(f"https://servicios.ine.es/wstempus/js/ES/DATOS_TABLA/{table}", params=params))
    return url, True


def _ine_rows(body: Any) -> dict[tuple[str, str], dict]:
    data = body.get("Data") if isinstance(body, dict) else body
    if not isinstance(data, list):
        raise Invalid("cuerpo sin series")
    rows: dict[tuple[str, str], dict] = {}
    for serie in data:
        if not isinstance(serie, dict) or not isinstance(serie.get("Data"), list):
            raise Invalid("serie sin datos")
        cod = serie.get("COD")
        if not isinstance(cod, str) or not cod:
            raise Invalid("serie sin COD")
        for obs in serie["Data"]:
            if not isinstance(obs, dict) or "Fecha" not in obs or isinstance(obs["Fecha"], (dict, list)):
                raise Invalid("observación sin fecha")
            v = obs.get("Valor")
            if isinstance(v, bool) or not (v is None or isinstance(v, (int, float))):
                raise Invalid("valor no numérico")
            rows[(cod, str(obs["Fecha"]))] = {k: obs[k] for k in INE_FIELDS if k in obs}
    return rows


async def _verify_ine(item: dict) -> dict:
    url, rebuilt = _ine_target(item)
    receipt = item.get("receipt") or {}
    mine_body = item.get("results")
    if receipt:
        sha = receipt.get("sha256")
        if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
            raise Invalid("sha256 del recibo no válido")
        if jcs_sha256(mine_body) != sha:  # FloatDomainError/IntegerDomainError son ValueError
            raise Invalid("los datos no coinciden con el hash de su recibo (manipulados)")
    mine = _ine_rows(mine_body)
    if not mine:
        raise Invalid("resultado sin observaciones")
    out = {"source": "ine-mcp", "table_id": item["table_id"], "url": url, "url_reconstructed": rebuilt,
           "receipt_retrieved_at": receipt.get("retrieved_at") if isinstance(receipt.get("retrieved_at"), str) else None}
    fetched = await _fetch(url, out)
    if "result" in fetched:
        return fetched
    body, now_at = fetched["body"], fetched["retrieved_at"]
    try:
        theirs = _ine_rows(body)
    except Invalid:
        return {**out, "result": "ERROR", "error": "respuesta de la fuente con forma inesperada"}
    out["retrieved_at"] = now_at
    out["identical_response"] = (jcs_sha256(body) == receipt["sha256"]) if receipt else None
    missing = [{"series": c, "period": p} for c, p in sorted(mine) if (c, p) not in theirs]
    changed = []
    for key in sorted(mine):
        if key in theirs and mine[key] != theirs[key]:
            a, b = mine[key], theirs[key]
            diff = sorted(set(a) | set(b))
            changed.append({"series": key[0], "period": key[1],
                            "receipt": {k: a.get(k) for k in diff if a.get(k) != b.get(k)},
                            "now": {k: b.get(k) for k in diff if a.get(k) != b.get(k)}})
    return {**out, "result": "GONE" if missing else "REVISED" if changed else "MATCH",
            "changed": changed, "missing": missing}


# ----------------------------------------------------------------------- Idescat


def _jsonstat_cells(ds: Any) -> dict[tuple[str, ...], dict]:
    """{(código por dimensión en orden `id`): {"value", "status"}} de un dataset JSON-stat 2.0."""
    if not isinstance(ds, dict) or ds.get("class") != "dataset":
        raise Invalid("no es un dataset JSON-stat")
    ids, size, dims = ds.get("id"), ds.get("size"), ds.get("dimension")
    if (not isinstance(ids, list) or not isinstance(size, list) or not isinstance(dims, dict) or len(ids) != len(size)
            or not ids or not all(isinstance(i, str) and isinstance(dims.get(i), dict) for i in ids)
            or not all(isinstance(s, int) and not isinstance(s, bool) and s >= 0 for s in size)):
        raise Invalid("id/size/dimension incoherentes")
    total = math.prod(size)
    if total > MAX_CELLS:
        raise Invalid("dataset demasiado grande")
    codes: list[list[str]] = []
    for name, n in zip(ids, size):
        cat = dims[name].get("category")
        if not isinstance(cat, dict):
            raise Invalid("dimensión sin categorías")
        index = cat.get("index")
        if index is None and isinstance(cat.get("label"), dict) and len(cat["label"]) == 1:
            index = list(cat["label"])
        if isinstance(index, list):
            order = index
        elif isinstance(index, dict) and all(isinstance(p, int) and not isinstance(p, bool) for p in index.values()):
            order = [None] * n
            for code, pos in index.items():
                if not 0 <= pos < n:
                    raise Invalid("índice de categoría fuera de rango")
                order[pos] = code
        else:
            raise Invalid("índice de categoría no válido")
        if len(order) != n or not all(isinstance(c, str) for c in order):
            raise Invalid("índice de categoría incoherente con size")
        codes.append(order)
    value, status = ds.get("value"), ds.get("status")

    def at(container, pos):
        if isinstance(container, list):
            return container[pos] if pos < len(container) else None, pos < len(container)
        if isinstance(container, dict):
            return container.get(str(pos)), str(pos) in container
        return container, container is not None  # status como cadena única

    if isinstance(value, list) and len(value) != total:
        raise Invalid("value no tiene tantas celdas como size")
    if not isinstance(value, (list, dict)):
        raise Invalid("value no válido")
    if status is not None and not isinstance(status, (str, list, dict)):
        raise Invalid("status no válido")
    cells: dict[tuple[str, ...], dict] = {}
    for pos, combo in enumerate(itertools.product(*codes)):
        v, present = at(value, pos)
        if not present:
            continue  # valor disperso ausente: no hay celda
        if isinstance(v, bool) or not (v is None or isinstance(v, (int, float, str))):
            raise Invalid("valor no válido")
        s, _ = at(status, pos) if status is not None else (None, False)
        if s is not None and not isinstance(s, str):
            raise Invalid("status no válido")
        cells[combo] = {"value": v, "status": s}
    return cells


async def _verify_idescat(ds: dict) -> dict:
    href = ds.get("href")
    if not isinstance(href, str) or not IDESCAT_URL_RE.fullmatch(href):
        raise Invalid("href del dataset no confiable")
    mine = _jsonstat_cells(ds)
    if not mine:
        raise Invalid("dataset sin celdas")
    updated = ds.get("updated") if isinstance(ds.get("updated"), str) else None
    out = {"source": "idescat-mcp", "url": href, "url_reconstructed": False, "receipt_retrieved_at": None,
           "receipt_updated": updated}
    fetched = await _fetch(href, out)
    if "result" in fetched:
        return fetched
    body, now_at = fetched["body"], fetched["retrieved_at"]
    try:
        theirs = _jsonstat_cells(body)
        if list(body["id"]) != list(ds["id"]):
            raise Invalid("dimensiones distintas")
    except Invalid:
        return {**out, "result": "ERROR", "error": "respuesta de la fuente con forma inesperada"}
    ids = ds["id"]
    out["retrieved_at"] = now_at
    out["updated"] = body.get("updated") if isinstance(body.get("updated"), str) else None
    missing = [dict(zip(ids, k)) for k in mine if k not in theirs]
    changed = []
    for k, a in mine.items():
        b = theirs.get(k)
        if b is not None and a != b:
            changed.append({"cell": dict(zip(ids, k)),
                            "receipt": {f: a[f] for f in a if a[f] != b[f]},
                            "now": {f: b[f] for f in a if a[f] != b[f]}})
    return {**out, "result": "GONE" if missing else "REVISED" if changed else "MATCH",
            "changed": changed, "missing": missing}


# ------------------------------------------------------------------------ común


async def _fetch(url: str, out: dict) -> dict:
    try:
        body, _, _, now_at = await http.get_json(url, http.NOTARY_HOSTS)
    except http.UpstreamError as e:
        if e.status == 404:
            return {**out, "result": "GONE", "changed": [], "missing": []}
        return {**out, "result": "ERROR", "error": "fuente no disponible"}
    if body is None:
        return {**out, "result": "GONE", "changed": [], "missing": []}
    return {"body": body, "retrieved_at": now_at.isoformat()}


def verify(doc: Any) -> tuple[int, dict]:
    """(código de salida, informe) de un documento ya leído de un MCP oficial."""
    doc = unwrap(doc)
    source = kind(doc)
    if source is None:
        raise Invalid("formato no reconocido")
    http.reset()  # asyncio.run crea un loop nuevo

    async def run() -> list[dict]:
        if source == "idescat-mcp":
            return [await _verify_idescat(doc)]
        return [await _verify_ine(item) for item in _ine_items(doc)]

    items = asyncio.run(run())
    overall = max((i["result"] for i in items), key=RESULTS.index)
    return CODES[overall], {"result": overall, "source": source, "items": items}
