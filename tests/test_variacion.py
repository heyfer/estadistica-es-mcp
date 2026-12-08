import json

import httpx
from conftest import DATOS_URL, SERIE_URL
from mcp.client import Client

from estadistica_es_mcp import http
from estadistica_es_mcp.server import mcp


async def setup_obs():
    async with Client(mcp) as client:
        r = await client.call_tool("ine_serie", {"cod": "IPC251852", "ultimos": 2})
    return r.structured_content["observations"]


async def vcall(a, b):
    async with Client(mcp) as client:
        return await client.call_tool("variacion", {"a": a, "b": b})


def err(r):
    assert r.is_error
    prefix = "Error executing tool variacion: "
    assert r.content[0].text.startswith(prefix)
    return json.loads(r.content[0].text[len(prefix):])


async def test_happy_path_exact_values_no_new_requests(net):
    a, b = await setup_obs()
    n = len(net.calls)
    r = await vcall(a, b)
    assert not r.is_error
    sc = r.structured_content
    assert sc["absoluta"] == 0.41 and sc["porcentual"] == 0.343
    assert sc["unit"] == "133" and sc["data_types"] == ["1", "1"]
    assert sc["receipts"] == [a["receipt"], b["receipt"]]
    assert net.calls[n:] == []


async def test_reversed():
    a, b = await setup_obs()
    sc = (await vcall(b, a)).structured_content
    assert sc["absoluta"] == -0.41 and sc["porcentual"] == -0.342


async def test_unit_mismatch_no_requests(net):
    a, b = await setup_obs()
    n = len(net.calls)
    e = err(await vcall(a, {**b, "unit": "999"}))
    assert e["code"] == "INVALID_ARGUMENT" and "unidades" in e["message"]
    assert net.calls[n:] == []


async def test_altered_value():
    a, b = await setup_obs()
    e = err(await vcall(a, {**b, "value": 200.0}))
    assert e["code"] == "INVALID_ARGUMENT" and "no coincide" in e["message"]


async def test_bad_receipt_urls(net):
    a, b = await setup_obs()
    n = len(net.calls)
    for url in ("https://evil.example/wstempus/js/ES/DATOS_SERIE/IPC251852?nult=2",
                DATOS_URL.replace("IPC251852", "IPC290751"),
                DATOS_URL + "&x=1",
                DATOS_URL.replace("nult=2", "nult=999"),
                DATOS_URL.replace("nult=2", "nult=\uff12")):  # dígito Unicode: no reproducible
        bad = {**b, "receipt": {**b["receipt"], "url": url}}
        assert err(await vcall(a, bad))["code"] == "INVALID_ARGUMENT", url
    assert net.calls[n:] == []


async def test_zero_base_value(net):
    net.mutate(DATOS_URL, lambda body: body["Data"][0].__setitem__("Valor", 0))
    a, b = await setup_obs()
    assert a["value"] == 0
    assert err(await vcall(a, b))["code"] == "INVALID_ARGUMENT"


async def test_wrong_input_types_are_errors():
    a, b = await setup_obs()
    no_receipt = {k: v for k, v in b.items() if k != "receipt"}
    for bad in ({**b, "value": "x"}, no_receipt, {**b, "series": 5}):
        assert (await vcall(a, bad)).is_error


async def test_upstream_error_passes_through(net):
    a, b = await setup_obs()
    http.reset()
    net.overrides[SERIE_URL] = httpx.Response(503)
    assert err(await vcall(a, b))["code"] == "UPSTREAM"
