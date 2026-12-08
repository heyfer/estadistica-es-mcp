"""Búsqueda de operaciones y series del INE (D-13). Referencias de catálogo: sin cifras, sin Receipt."""
import re
import unicodedata
from datetime import datetime

from pydantic import BaseModel

from . import freshness, http
from .ine import BASE, BASE_CACHE, MALFORMED, fail

MAX_RESULTS = 50
MAX_TABLES = 10  # D-13: tope de tablas consultadas por búsqueda
MAX_TEXT = 100
OP_RE = r"[A-Za-z0-9]{1,20}"
COD_RE = r"[A-Za-z0-9]{1,30}"


class OperacionRef(BaseModel):
    id: int
    codigo: str
    nombre: str


class SerieRef(BaseModel):
    cod: str
    nombre: str


def _norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).casefold()


def _tokens(texto: str) -> list[str]:
    toks = re.findall(r"[a-z0-9]+", _norm(texto))
    if not 1 <= len(texto) <= MAX_TEXT or not toks:
        raise fail("INVALID_ARGUMENT", "texto debe tener entre 1 y 100 caracteres con alguna letra o cifra")
    return toks


def _id(v) -> bool:
    return type(v) is int and v > 0


def _clip(s: str) -> str:
    return s.strip()[:200]  # RN-09: dato de la fuente, recortado


async def _operaciones() -> list[dict]:
    body, *_ = await http.get_json(f"{BASE}/OPERACIONES_DISPONIBLES")
    if not (isinstance(body, list) and body and all(
            isinstance(o, dict) and _id(o.get("Id")) and isinstance(o.get("Nombre"), str)
            and isinstance(o.get("Codigo"), str) for o in body)):
        raise fail("UPSTREAM", MALFORMED)
    return body


async def ine_buscar_operaciones(texto: str) -> list[OperacionRef]:
    toks = _tokens(texto)
    try:
        ops = await _operaciones()
    except http.UpstreamError as e:
        raise fail("UPSTREAM", str(e)) from None
    return [OperacionRef(id=o["Id"], codigo=_clip(o["Codigo"]), nombre=_clip(o["Nombre"]))
            for o in ops if all(t in _norm(f"{o['Nombre']} {o['Codigo']}") for t in toks)][:MAX_RESULTS]


def _tabla_ok(t) -> bool:
    return isinstance(t, dict) and _id(t.get("Id")) and isinstance(t.get("Nombre"), str)


def _modificada(t: dict) -> datetime:
    # "Fri Nov 13 09:00:00 CET 2026": se ignora la zona (solo ordena); shortcut: parseo manual, sin zona
    p = t.get("Ultima_Modificacion")
    if not isinstance(p, str) or len(p.split()) != 6:
        raise ValueError
    return datetime.strptime(" ".join(p.split()[:4] + p.split()[5:]), "%a %b %d %H:%M:%S %Y")


def _bases(clasifs) -> dict[int, "freshness.date"]:
    if not (isinstance(clasifs, list) and clasifs and all(
            isinstance(c, dict) and _id(c.get("Id")) and isinstance(c.get("Nombre"), str) for c in clasifs)):
        raise ValueError
    # shortcut: regla D-12 duplicada de freshness.evaluate; extraer un helper común si cambia
    days = [(c, freshness._day(c.get("Fecha"))) for c in clasifs]
    return {c["Id"]: d for c, d in days if re.match(r"Base \d{4}", c["Nombre"])}


async def ine_buscar_series(operacion: str, texto: str, incluir_bases_antiguas: bool = False) -> list[SerieRef]:
    if not re.fullmatch(OP_RE, operacion):  # A4: antes de cualquier petición
        raise fail("INVALID_ARGUMENT", "operación inválida")
    toks = _tokens(texto)
    try:
        ops = await _operaciones()
        op = next((o for o in ops if o["Codigo"].casefold() == operacion.casefold() or str(o["Id"]) == operacion), None)
        if op is None:
            raise fail("NOT_FOUND", f"la operación {operacion} no existe")
        if not re.fullmatch(OP_RE, op["Codigo"]):  # A4: el código sale del INE y va a la URL
            raise fail("UPSTREAM", MALFORMED)
        tablas, *_ = await http.get_json(f"{BASE}/TABLAS_OPERACION/{op['Codigo']}")
        tablas = [] if tablas is None else tablas  # D-13: {} o 0 ⇒ UPSTREAM, no lista vacía
        if not (isinstance(tablas, list) and all(_tabla_ok(t) for t in tablas)):
            raise fail("UPSTREAM", MALFORMED)
        try:
            mod = {t["Id"]: _modificada(t) for t in tablas}
            bases = {} if incluir_bases_antiguas or not tablas else _bases(
                (await http.get_json(f"{BASE}/CLASIFICACIONES_OPERACION/{op['Id']}"))[0])
        except (ValueError, TypeError, OverflowError, OSError):
            raise fail("UPSTREAM", MALFORMED) from None
        hoy = freshness.today()
        abiertas = [t for t in tablas if "Anyo_Periodo_fin" not in t]  # D-13: las cerradas traen Anyo_Periodo_fin
        cand = tablas if incluir_bases_antiguas else abiertas
        cand = sorted(cand, key=lambda t: (not any(k in _norm(t["Nombre"]) for k in toks), -mod[t["Id"]].timestamp(), t["Id"]))
        res: dict[str, SerieRef] = {}
        for t in cand[:MAX_TABLES]:
            lista, *_ = await http.get_json(f"{BASE_CACHE}/SERIES_TABLA/{t['Id']}")
            if not (isinstance(lista, list) and all(
                    isinstance(s, dict) and isinstance(s.get("COD"), str) and re.fullmatch(COD_RE, s["COD"])
                    and isinstance(s.get("Nombre"), str)
                    and (s.get("FK_Clasificacion") is None or _id(s["FK_Clasificacion"])) for s in lista)):
                raise fail("UPSTREAM", MALFORMED)
            for s in lista:
                antigua = s.get("FK_Clasificacion") in bases and any(
                    d > bases[s["FK_Clasificacion"]] and d < hoy for d in bases.values())  # D-12
                if not antigua and s["COD"] not in res and all(k in _norm(s["Nombre"]) for k in toks):
                    res[s["COD"]] = SerieRef(cod=s["COD"], nombre=_clip(s["Nombre"]))
            if len(res) >= MAX_RESULTS:  # shortcut: corta al llenar el tope; las tablas siguientes no se validan
                break
    except http.UpstreamError as e:
        raise fail("UPSTREAM", str(e)) from None
    return list(res.values())[:MAX_RESULTS]
