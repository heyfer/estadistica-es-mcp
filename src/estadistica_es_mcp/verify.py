"""CLI `verify <recibo.json>` (RF-10, D-16). No arranca el servidor MCP.

Acepta recibos propios (`ine_serie`/`ine_tabla`) y, como notario, respuestas de los MCP
oficiales del INE y de Idescat (ver notary.py).
"""
import asyncio
import json
import os
import re
import sys

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ValidationError

from . import http, ine, notary
from .receipt import ErrorBody, Observation, canonical_sha256

URL_RE = re.compile(r"https://servicios\.ine\.es/wstempus/js/ES/DATOS_SERIE/([A-Z0-9]{1,30})\?nult=([0-9]{1,3})",
                    re.ASCII)
FIELDS = ("value", "unit", "data_type")
CODES = {"MATCH": 0, "REVISED": 1, "GONE": 2, "INVALID": 3, "ERROR": 4}


class ReceiptFile(BaseModel):
    observations: list[Observation]


def _out(result: str, url=None, receipt_at=None, now_at=None, changed=(), missing=()) -> int:
    print(json.dumps({"result": result, "url": url, "receipt_retrieved_at": receipt_at,
                      "retrieved_at": now_at, "changed": list(changed), "missing": list(missing)}))
    return CODES[result]


MAX_BYTES = 10 * 1024 * 1024


def _reject(c: str):
    raise ValueError(f"constante JSON no permitida: {c}")


def _invalid(why: str) -> int:
    print(why, file=sys.stderr)
    return _out("INVALID")


def _rows(obs) -> list[dict]:
    return [{k: getattr(o, k) for k in ("series", "period", *FIELDS)} for o in obs]


def _notarize(doc) -> int:
    """Respuesta de un MCP oficial (INE o Idescat): informe con un resultado por tabla."""
    try:
        code, report = notary.verify(doc)
    except (ValueError, TypeError, KeyError, RecursionError) as e:  # notary.Invalid ⊂ ValueError
        print(str(e) if isinstance(e, notary.Invalid) else "documento con formato inválido", file=sys.stderr)
        return _out("INVALID")
    print(json.dumps(report, ensure_ascii=False))
    return code


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        return _invalid("uso: estadistica-es-mcp verify <recibo.json>")
    try:  # fichero no confiable: cualquier fallo de lectura/forma/hash ⇒ INVALID
        if os.stat(argv[0]).st_size > MAX_BYTES:
            return _invalid("recibo demasiado grande")
        with open(argv[0], encoding="utf-8") as f:
            doc = notary.unwrap(json.load(f, parse_constant=_reject))
        if not (isinstance(doc, dict) and "observations" in doc):
            return _notarize(doc)
        obs = ReceiptFile.model_validate(doc).observations
        if not obs or any(o.receipt != obs[0].receipt for o in obs) or len({o.period for o in obs}) != len(obs):
            return _invalid("recibo inconsistente")
        receipt = obs[0].receipt
        if canonical_sha256(_rows(obs)) != receipt.sha256:  # rfc8785 FloatDomainError es ValueError
            return _invalid("el fichero no coincide con su hash (manipulado)")
    except (OSError, ValueError, ValidationError, RecursionError):  # JSONDecodeError/UnicodeDecodeError ⊂ ValueError
        return _invalid("recibo ilegible o con formato inválido")
    m = URL_RE.fullmatch(receipt.url)
    if not m or ine.datos_url(m[1], int(m[2])) != receipt.url or any(o.series != m[1] for o in obs):
        return _invalid("url del recibo no confiable")
    cod, n = m[1], int(m[2])
    if not 1 <= n <= 120:
        return _invalid("nult fuera de rango")
    receipt_at = receipt.retrieved_at.isoformat()
    http.reset()  # asyncio.run crea un loop nuevo: lock y caché del anterior no valen
    try:
        url, rows, _, _, _, now_at, _ = asyncio.run(ine.fetch_rows(cod, n))
    except ToolError as e:
        try:
            code = ErrorBody.model_validate_json(str(e)).code
        except ValueError:
            code = "UPSTREAM"
        if code == "NOT_FOUND":
            return _out("GONE", receipt.url, receipt_at)
        print(code, file=sys.stderr)
        return _out("ERROR", receipt.url, receipt_at)
    except http.UpstreamError as e:
        if e.status == 404:
            return _out("GONE", receipt.url, receipt_at)
        print("UPSTREAM", file=sys.stderr)
        return _out("ERROR", receipt.url, receipt_at)
    now_at = now_at.isoformat()
    fresh = {r["period"]: r for r in rows}
    missing = sorted(o.period for o in obs if o.period not in fresh)
    if missing:
        return _out("GONE", url, receipt_at, now_at, missing=missing)
    mine = _rows(obs)
    theirs = [fresh[o.period] for o in obs]
    if canonical_sha256(theirs) == canonical_sha256(mine):
        return _out("MATCH", url, receipt_at, now_at)
    changed = [{"period": a["period"], "receipt": {k: a[k] for k in FIELDS if a[k] != b[k]},
                "now": {k: b[k] for k in FIELDS if a[k] != b[k]}}
               for a, b in sorted(zip(mine, theirs), key=lambda p: p[0]["period"]) if a != b]
    return _out("REVISED", url, receipt_at, now_at, changed=changed)
