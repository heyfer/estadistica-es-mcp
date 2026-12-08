import hashlib
import json

import httpx
import pytest
import rfc8785
from conftest import DATOS_URL, SERIE_URL
from mcp.client import Client

import hostile
from estadistica_es_mcp import http
from estadistica_es_mcp.server import mcp


async def call(**args):
    async with Client(mcp) as client:
        return await client.call_tool("ine_serie", args)


async def test_happy_path_values_and_period():
    r = await call(cod="IPC251852", ultimos=2)
    assert not r.is_error
    obs = r.structured_content["observations"]
    assert [(o["period"], o["value"]) for o in obs] == [("2025-11", 119.532), ("2025-12", 119.942)]


PINNED_SHA = "d0c8efd9f0ba14b5c778e9764747972d063b2cc9c0531fcb51997795ff42ce60"


def err(r):
    assert r.is_error
    prefix = "Error executing tool ine_serie: "  # el SDK 2.3.0 antepone esto a ToolError
    assert r.content[0].text.startswith(prefix)
    return json.loads(r.content[0].text[len(prefix):])


async def test_period_is_never_utc(net):
    fx = net.load(DATOS_URL)
    # la Fecha de diciembre cae en noviembre en UTC (1764543600000 = 2025-11-30T23:00Z)
    assert fx["body"]["Data"][1]["Fecha"] == 1764543600000
    r = await call(cod="IPC251852", ultimos=2)
    assert r.structured_content["observations"][1]["period"] == "2025-12"


async def test_receipt_fields_and_canonical_hash():
    r = await call(cod="ipc251852", ultimos=2)
    obs = r.structured_content["observations"]
    rc = obs[0]["receipt"]
    assert rc["source"] == "INE" and rc["url"] == DATOS_URL
    assert rc["etag"] and rc["last_modified"] and rc["retrieved_at"]
    assert all(o["receipt"] == rc for o in obs)
    rows = [{"series": "IPC251852", "period": p, "value": v, "unit": "133", "data_type": "1"}
            for p, v in (("2025-11", 119.532), ("2025-12", 119.942))]
    assert rc["sha256"] == hashlib.sha256(rfc8785.dumps(rows)).hexdigest()
    assert rc["sha256"] == PINNED_SHA


async def test_sha_stable_across_runs(net):
    a = (await call(cod="IPC251852", ultimos=2)).structured_content["observations"][0]["receipt"]["sha256"]
    http.reset()
    b = (await call(cod="IPC251852", ultimos=2)).structured_content["observations"][0]["receipt"]["sha256"]
    assert a == b and len(net.calls) == 8


@pytest.mark.parametrize("args", [
    {"cod": "../x"}, {"cod": "IPC251852?nult=999"}, {"cod": "a b"}, {"cod": ""},
    {"cod": "IPC251852", "ultimos": 0}, {"cod": "IPC251852", "ultimos": 121},
])
async def test_invalid_args_make_no_request(net, args):
    assert err(await call(**args))["code"] == "INVALID_ARGUMENT"
    assert net.calls == []


async def test_not_found():
    assert err(await call(cod="XXX000000"))["code"] == "NOT_FOUND"


async def test_confidential(net):
    net.mutate(DATOS_URL, lambda b: b["Data"][0].update(Secreto=True))
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "CONFIDENTIAL"


@pytest.mark.parametrize("url,field,value", [
    (SERIE_URL, "FK_Periodicidad", 3), (SERIE_URL, "FK_Escala", 3), (DATOS_URL, "FK_Escala", 3),
])
async def test_unsupported_periodicity_or_scale(net, url, field, value):
    net.mutate(url, lambda b: b.update({field: value}))
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "INVALID_ARGUMENT"


async def test_period_out_of_range(net):
    net.mutate(DATOS_URL, lambda b: b["Data"][0].update(FK_Periodo=13))
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "INVALID_ARGUMENT"


async def test_5xx_retried_then_upstream(net):
    net.overrides[SERIE_URL] = httpx.Response(503, text="<html>EVIL-UPSTREAM-TEXT</html>")
    e = err(await call(cod="IPC251852", ultimos=2))
    assert e["code"] == "UPSTREAM" and "EVIL" not in e["message"]
    assert len(net.calls) == 4 and net.sleeps == [0.5, 1, 2]


async def test_4xx_not_retried(net):
    net.overrides[SERIE_URL] = httpx.Response(404, text="<html>EVIL</html>")
    e = err(await call(cod="IPC251852", ultimos=2))
    assert e["code"] == "UPSTREAM" and "EVIL" not in e["message"]
    assert len(net.calls) == 1 and net.sleeps == []


async def test_redirect_not_followed(net):
    net.overrides[SERIE_URL] = httpx.Response(302, headers={"Location": "https://evil.example/"})
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"
    assert net.calls == [SERIE_URL]


async def test_rate_limit_gap(net):
    await call(cod="IPC251852", ultimos=2)  # 4 peticiones seguidas
    assert len(net.times) == 4 and all(b - a >= 0.2 for a, b in zip(net.times, net.times[1:]))


async def test_cache_hit_keeps_retrieved_at_then_expires(net):
    first = (await call(cod="IPC251852", ultimos=2)).structured_content["observations"][0]["receipt"]
    assert len(net.calls) == 4
    net.now += 100
    again = (await call(cod="IPC251852", ultimos=2)).structured_content["observations"][0]["receipt"]
    assert len(net.calls) == 4 and again["retrieved_at"] == first["retrieved_at"]
    net.now += 3601
    await call(cod="IPC251852", ultimos=2)
    assert len(net.calls) == 8


@pytest.mark.parametrize("url,fn", [
    (SERIE_URL, lambda b: [1, 2]),
    (DATOS_URL, lambda b: [1, 2]),
    (DATOS_URL, lambda b: b.update(Data=[5])),
    (DATOS_URL, lambda b: b.update(Nombre=5)),
])
async def test_malformed_upstream_shape_is_typed_upstream(net, url, fn):
    net.mutate(url, fn)
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"


async def test_decoding_error_is_upstream(net):
    net.overrides[SERIE_URL] = httpx.DecodingError("bad gzip")
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"


async def test_sdk_schema_error_is_plain_error():
    r = await call(cod="IPC251852", ultimos="x")
    assert r.is_error


@pytest.mark.parametrize("v", ["NaN", "Infinity", "-Infinity"])
async def test_non_finite_value_is_malformed_upstream(net, v):
    net.mutate(DATOS_URL, lambda b: b["Data"][0].update(Valor=v))
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"


_ROW_FIELDS = ["Anyo", "FK_Periodo", "Valor", "FK_TipoDato"]


@pytest.mark.parametrize("wrong", [v for _, v in hostile.WRONG_TYPES], ids=[i for i, _ in hostile.WRONG_TYPES])
@pytest.mark.parametrize("field", _ROW_FIELDS + ["FK_Unidad"])
async def test_wrong_type_upstream_field_is_typed_upstream(net, field, wrong):
    # untrusted-input.md 1: todo campo usado se tipa antes de construir filas; nada sin tipar al cliente
    if type(wrong) is int and field != "Anyo":
        pytest.skip("int es válido para este campo")
    if field == "FK_Unidad":
        net.mutate(DATOS_URL, lambda b: b.update(FK_Unidad=wrong))
    else:
        net.mutate(DATOS_URL, lambda b: b["Data"][0].update({field: wrong}))
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"


@pytest.mark.parametrize("field,value", [("Anyo", 10000), ("Anyo", 999), ("Anyo", "2025 "), ("Valor", "1.5"),
                                         ("FK_TipoDato", 0), ("FK_Unidad", 0),
                                         ("Valor", 10**400), ("Valor", -10**400)])
async def test_out_of_domain_upstream_field_is_typed_upstream(net, field, value):
    if field == "FK_Unidad":
        net.mutate(DATOS_URL, lambda b: b.update(FK_Unidad=value))
    else:
        net.mutate(DATOS_URL, lambda b: b["Data"][0].update({field: value}))
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"
