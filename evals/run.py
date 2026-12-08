"""Runner determinista del golden set (D-19). Seam: `main(argv) -> int`.

Su única vía de red es el servidor MCP en proceso (`Client(estadistica_es_mcp.server.mcp)`). El runner NUNCA
descarga la URL `oraculo`: esa página la lee el humano para confirmar cada caso.
"""
import argparse
import asyncio
import hashlib
import importlib.metadata
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml
from mcp.client import Client

from estadistica_es_mcp import http
from estadistica_es_mcp.receipt import canonical_sha256
from estadistica_es_mcp.server import mcp

GOLDEN = Path(__file__).parent / "golden.yaml"
RUNS = Path(__file__).parent / "runs"

TIPOS = ("valor", "derivado", "obsolescencia", "rechazo")
TOOLS = ("ine_serie", "ine_tabla", "ine_buscar_series", "ine_buscar_operaciones")
ID = re.compile(r"G-[0-9]{2}", re.ASCII)
ORACULO = re.compile(r"https://www\.ine\.es/[^\s]*", re.ASCII)
SERIE = re.compile(r"[A-Z0-9]{1,20}", re.ASCII)
PERIODO = re.compile(r"[0-9]{4}-[0-9]{2}", re.ASCII)
ERRORES = ("NOT_FOUND", "INVALID_ARGUMENT")
PREFIX = "Error executing tool {}: "


class _Loader(yaml.SafeLoader):
    """YAML 1.1 convierte yes/no/on/off en bool; aquí solo `true`/`false` literales lo son (D-19)."""


_Loader.yaml_implicit_resolvers = {
    k: [(t, r) for t, r in v if t != "tag:yaml.org,2002:bool"] for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|false)$"), list("tf"))


class Invalid(Exception):
    pass


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def _str(x):
    return type(x) is str and x != ""


def _need(ok, msg):
    if not ok:
        raise Invalid(msg)


def _keys(d, required, optional=()):
    if not (type(d) is dict and set(required) <= set(d) <= set(required) | set(optional)):
        raise Invalid("claves inválidas" + (f": {sorted(map(str, d))}"[:80] if type(d) is dict else ""))


def _arg(v):
    """Valores de args: str, int positivo, o dict plano str->str (filtros). Nada anidado."""
    if type(v) is str or (type(v) is int and v > 0):
        return True
    return type(v) is dict and all(type(k) is str and type(x) is str for k, x in v.items())


def validate_case(c) -> None:
    _need(type(c) is dict, "caso no es un mapa")
    _keys(c, ("id", "tipo", "pregunta", "llamada", "esperado", "oraculo", "confirmado"), ("nota",))
    cid = c["id"]
    _need(type(cid) is str and ID.fullmatch(cid), f"id inválido {cid!r}")
    tipo, ll, esp = c["tipo"], c["llamada"], c["esperado"]
    _need(tipo in TIPOS, f"{cid}: tipo inválido")
    _need(_str(c["pregunta"]), f"{cid}: pregunta")
    _need(type(c["oraculo"]) is str and ORACULO.fullmatch(c["oraculo"]), f"{cid}: oraculo debe ser https://www.ine.es/...")
    _need(type(c["confirmado"]) is bool, f"{cid}: confirmado debe ser true/false")
    _need("nota" not in c or type(c["nota"]) is str, f"{cid}: nota")
    _keys(ll, ("tool", "args"))
    tool, args = ll["tool"], ll["args"]
    _need(type(args) is dict and all(type(k) is str and _arg(v) for k, v in args.items()), f"{cid}: args")
    _need("ultimos" not in args or (type(args["ultimos"]) is int and args["ultimos"] > 0), f"{cid}: ultimos")
    if tipo == "derivado":
        _need(tool == "variacion", f"{cid}: derivado usa tool variacion")
        _keys(args, ("serie", "desde", "hasta", "ultimos"))
        _need(type(args["serie"]) is str and SERIE.fullmatch(args["serie"]) and all(
            type(args[k]) is str and PERIODO.fullmatch(args[k]) for k in ("desde", "hasta")), f"{cid}: args de variacion")
        _keys(esp, ("absoluta", "porcentual"))
        _need(_num(esp["absoluta"]) and _num(esp["porcentual"]), f"{cid}: esperado numérico")
        return
    _need(type(tool) is str and tool in TOOLS, f"{cid}: tool desconocida")
    if tipo == "valor":
        _need(tool in ("ine_serie", "ine_tabla"), f"{cid}: valor solo con ine_serie/ine_tabla")
        _keys(esp, ("serie", "periodo", "valor"), ("data_type",))
        _need(type(esp["serie"]) is str and SERIE.fullmatch(esp["serie"]), f"{cid}: serie")
        _need(type(esp["periodo"]) is str and PERIODO.fullmatch(esp["periodo"]), f"{cid}: periodo")
        _need(_num(esp["valor"]), f"{cid}: valor debe ser número finito (no bool)")
        _need("data_type" not in esp or _str(esp["data_type"]), f"{cid}: data_type")
    elif tipo == "obsolescencia":
        _need(type(esp) is dict and esp and set(esp) <= {"status", "contiene", "no_contiene"}, f"{cid}: esperado")
        if "status" in esp:
            _need(tool in ("ine_serie", "ine_tabla") and esp["status"] in ("vigente", "desactualizada", "discontinuada"), f"{cid}: status")
        for k in ("contiene", "no_contiene"):
            if k in esp:
                _need(tool == "ine_buscar_series" and type(esp[k]) is list and esp[k] and all(_str(x) for x in esp[k]), f"{cid}: {k}")
    else:
        _keys(esp, ("error",))
        _need(esp["error"] in ERRORES, f"{cid}: error")


def load_golden():
    try:
        data = yaml.load(Path(GOLDEN).read_text("utf-8"), Loader=_Loader)
    except (OSError, UnicodeDecodeError, yaml.YAMLError, RecursionError) as e:
        raise Invalid(f"golden ilegible: {type(e).__name__}")
    _need(type(data) is list and data, "el golden debe ser una lista no vacía")
    for c in data:
        validate_case(c)
    ids = [c["id"] for c in data]
    _need(len(set(ids)) == len(ids), "ids duplicados")
    return data


def counts(cases):
    return {t: sum(c["tipo"] == t for c in cases) for t in TIPOS}


async def call(client, tool, args):
    return await client.call_tool(tool, args)


def _fail(msg):
    return False, msg


async def check_valor(client, c):
    ll, esp = c["llamada"], c["esperado"]
    r = await call(client, ll["tool"], ll["args"])
    if r.is_error:
        return _fail("is_error: " + r.content[0].text[:120])
    sc = r.structured_content
    obs = sc["observations"]
    if not all(o["receipt"]["source"] == "INE" for o in obs):
        return _fail("receipt.source != INE")
    st = sc["freshness"]["status"]
    if type(st) is not str:
        return _fail("falta freshness.status")
    mine = [o for o in obs if o["series"] == esp["serie"]]
    hit = [o for o in mine if o["period"] == esp["periodo"]]
    if len(hit) != 1:
        return _fail(f"observación {esp['serie']} {esp['periodo']} ausente")
    o = hit[0]
    if o["value"] != esp["valor"]:
        return _fail(f"valor {o['value']} != {esp['valor']}")
    if "data_type" in esp and o["data_type"] != esp["data_type"]:
        return _fail(f"data_type {o['data_type']} != {esp['data_type']}")
    # URL literal del contrato (no ine.datos_url): detecta deriva de la construcción de URL del servidor
    url = f"https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/{esp['serie']}?nult={ll['args'].get('ultimos', 12)}"
    if o["receipt"]["url"] != url:
        return _fail(f"receipt.url {o['receipt']['url']} != {url}")
    if o["receipt"]["sha256"] != canonical_sha256(mine):
        return _fail("receipt.sha256 != hash canónico de las observaciones")
    return True, f"{o['value']} ({st})"


async def check_derivado(client, c):
    a = c["llamada"]["args"]
    esp = c["esperado"]
    r = await call(client, "ine_serie", {"cod": a["serie"], "ultimos": a["ultimos"]})
    if r.is_error:
        return _fail("ine_serie is_error")
    by = {o["period"]: o for o in r.structured_content["observations"]}
    if a["desde"] not in by or a["hasta"] not in by:
        return _fail("periodo ausente")
    v = await call(client, "variacion", {"a": by[a["desde"]], "b": by[a["hasta"]]})
    if v.is_error:
        return _fail("variacion is_error: " + v.content[0].text[:120])
    sc = v.structured_content
    if len(sc["receipts"]) != 2:
        return _fail("se esperaban 2 recibos")
    if sc["absoluta"] != esp["absoluta"] or sc["porcentual"] != esp["porcentual"]:
        return _fail(f"{sc['absoluta']}/{sc['porcentual']} != {esp['absoluta']}/{esp['porcentual']}")
    return True, f"{sc['absoluta']}/{sc['porcentual']}"


async def check_obsolescencia(client, c):
    ll, esp = c["llamada"], c["esperado"]
    r = await call(client, ll["tool"], ll["args"])
    if r.is_error:
        return _fail("is_error: " + r.content[0].text[:120])
    sc = r.structured_content
    if "status" in esp:
        if sc["freshness"]["status"] != esp["status"]:
            return _fail(f"status {sc['freshness']['status']} != {esp['status']}")
        return True, sc["freshness"]["status"]
    cods = [s["cod"] for s in sc["result"]]
    for x in esp.get("contiene", []):
        if x not in cods:
            return _fail(f"falta {x}")
    for x in esp.get("no_contiene", []):
        if x in cods:
            return _fail(f"sobra {x}")
    return True, f"{len(cods)} resultados"


async def check_rechazo(client, c):
    ll, esp = c["llamada"], c["esperado"]
    r = await call(client, ll["tool"], ll["args"])
    if not r.is_error:
        return _fail("no hubo error")
    pre = PREFIX.format(ll["tool"])
    txt = r.content[0].text
    if not txt.startswith(pre):
        return _fail("error sin cuerpo tipado")
    code = json.loads(txt[len(pre):]).get("code")
    if code != esp["error"]:
        return _fail(f"{code} != {esp['error']}")
    if r.structured_content:
        return _fail("structured_content con datos")
    return True, code


CHECKS = {"valor": check_valor, "derivado": check_derivado, "obsolescencia": check_obsolescencia, "rechazo": check_rechazo}


async def run_all(cases):
    out = []
    async with Client(mcp) as client:
        for c in cases:
            try:
                ok, det = await CHECKS[c["tipo"]](client, c)
            except Exception as e:  # un caso roto no aborta el resto
                ok, det = False, f"{type(e).__name__}: {e}"[:160]
            out.append({"id": c["id"], "tipo": c["tipo"], "confirmado": c["confirmado"],
                        "resultado": "pass" if ok else "fail", "detalle": det})
    return out


def summarize(res):
    conf = [r for r in res if r["confirmado"]]
    unc = [r for r in res if not r["confirmado"]]

    def n(xs, v):
        return sum(r["resultado"] == v for r in xs)

    return {"confirmados": len(conf), "pasados": n(conf, "pass"), "fallidos": n(conf, "fail"),
            "sin_confirmar": {"pasados": n(unc, "pass"), "fallidos": n(unc, "fail")}, "total": len(res)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="evals.run")
    ap.add_argument("--seed", type=int, default=0)  # solo se registra: el runner es determinista
    ap.add_argument("--check", action="store_true")
    ns = ap.parse_args(argv)
    try:
        cases = load_golden()
        if ns.check:
            n = counts(cases)
            _need(len(cases) >= 20 and (n["valor"], n["obsolescencia"], n["rechazo"]) == (12, 4, 4), f"recuento {n}")
            print(json.dumps({"ok": True, "total": len(cases), **n}))
            return 0
    except Invalid as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 3
    http.reset()
    started = datetime.now(timezone.utc)
    res = asyncio.run(run_all(cases))
    resumen = summarize(res)
    RUNS.mkdir(parents=True, exist_ok=True)
    with open(RUNS / f"{started:%Y-%m-%dT%H%M%S.%fZ}.json", "x", encoding="utf-8") as fh:
        fh.write(json.dumps({
        "model": "none", "server_version": importlib.metadata.version("estadistica-es-mcp"), "seed": ns.seed,
        "started_at": started.isoformat(), "golden_sha256": hashlib.sha256(Path(GOLDEN).read_bytes()).hexdigest(),
        "resumen": resumen, "casos": res}, ensure_ascii=False, indent=2))
    print(json.dumps(resumen))
    if resumen["confirmados"] == 0:
        return 2
    return 1 if resumen["fallidos"] else 0


if __name__ == "__main__":
    sys.exit(main())
