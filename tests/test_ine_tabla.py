import json

import httpx
import pytest
from conftest import BASE, CAL_URL, CLASIF_URL, DATOS_URL, SERIE_URL
from mcp.client import Client
from test_ine_serie import PINNED_SHA

from estadistica_es_mcp.server import mcp

CACHE = "https://servicios.ine.es/wstempus/jsCache/ES"
TABLA_URL = f"{CACHE}/SERIES_TABLA/50902?tip=M"
VAR_URL = f"{BASE}/VARIABLE/"
GRUPO, TIPO, TERR = "Grupos ECOICOP", "Tipo de dato", "Totales Territoriales"  # nombres de las fixtures VARIABLE/*
OK = {GRUPO: "Índice general", TIPO: "Índice"}


async def call(tool="ine_tabla", **args):
    async with Client(mcp) as client:
        return await client.call_tool(tool, args)


def err(r):
    assert r.is_error
    prefix = "Error executing tool ine_tabla: "
    assert r.content[0].text.startswith(prefix)
    return json.loads(r.content[0].text[len(prefix):])


async def test_filtered_table_returns_only_that_series_same_as_ine_serie():
    r = await call(tabla="50902", filtros=OK, ultimos=2)
    assert not r.is_error
    obs = r.structured_content["observations"]
    assert {o["series"] for o in obs} == {"IPC251852"}
    assert [o["period"] for o in obs] == ["2025-11", "2025-12"]
    assert obs[0]["receipt"]["sha256"] == PINNED_SHA and obs[0]["receipt"]["url"] == DATOS_URL
    s = await call("ine_serie", cod="IPC251852", ultimos=2)
    assert obs == s.structured_content["observations"]
    assert r.structured_content["freshness"] == s.structured_content["freshness"]


def var_urls():
    return {f"{VAR_URL}{n}" for n in (349, 762, 3)}


def only_metadata(net):
    assert set(net.calls) <= {TABLA_URL} | var_urls()


async def test_invalid_value_lists_allowed_values_without_fetching_data(net):
    e = err(await call(tabla="50902", filtros={GRUPO: "Inexistente"}, ultimos=2))
    assert e["code"] == "INVALID_ARGUMENT"
    assert "Índice general" in e["allowed"] and "Transporte" in e["allowed"]
    assert e["allowed"] == sorted(set(e["allowed"])) and "Índice general" not in e["message"]
    only_metadata(net)


async def test_invalid_variable_lists_variable_names(net):
    e = err(await call(tabla="50902", filtros={"Foo": "x"}, ultimos=2))
    assert e["code"] == "INVALID_ARGUMENT" and e["allowed"] == sorted([GRUPO, TIPO, TERR])
    only_metadata(net)


async def test_existing_errors_do_not_gain_allowed_field():
    r = await call("ine_serie", cod="XXX000000")
    assert "allowed" not in json.loads(r.content[0].text.split(": ", 1)[1])


async def test_case_and_whitespace_insensitive_filters():
    r = await call(tabla="50902", filtros={f" {GRUPO.upper()} ": " índice GENERAL", TIPO: "índice"}, ultimos=2)
    assert {o["series"] for o in r.structured_content["observations"]} == {"IPC251852"}


async def test_filtros_vacio_exceeds_cap_before_any_data_request(net):
    e = err(await call(tabla="50902", filtros={}, ultimos=2))
    assert e["code"] == "INVALID_ARGUMENT" and "allowed" not in e
    only_metadata(net)


async def test_duplicate_normalized_filter_keys_rejected(net):
    e = err(await call(tabla="50902", filtros={TIPO: "Índice", f" {TIPO.lower()}": "Variación anual"}, ultimos=2))
    assert e["code"] == "INVALID_ARGUMENT" and net.calls == []


@pytest.mark.parametrize("args", [
    {"tabla": "../x"}, {"tabla": ""}, {"tabla": "50902?x=1"}, {"tabla": "12345678901"}, {"tabla": "５０９０２"},
    {"ultimos": 0}, {"ultimos": 121},
    {"filtros": {f"k{i}": "v" for i in range(11)}},
    {"filtros": {"k" * 101: "v"}}, {"filtros": {"k": "v" * 101}},
])
async def test_invalid_args_make_no_request(net, args):
    base = {"tabla": "50902", "filtros": OK, "ultimos": 2}
    assert err(await call(**{**base, **args}))["code"] == "INVALID_ARGUMENT"
    assert net.calls == []


async def test_non_str_filter_value_is_plain_sdk_error(net):
    r = await call(tabla="50902", filtros={TIPO: 5}, ultimos=2)
    assert r.is_error and net.calls == []


async def test_unknown_table_404_is_not_found(net):
    url = f"{CACHE}/SERIES_TABLA/99999?tip=M"
    net.overrides[url] = httpx.Response(404, text="<html>EVIL-UPSTREAM-TEXT</html>")
    e = err(await call(tabla="99999", filtros=OK, ultimos=2))
    assert e["code"] == "NOT_FOUND" and "EVIL" not in e["message"] and net.calls == [url]


async def test_unknown_table_empty_body_is_not_found(net):
    net.overrides[TABLA_URL] = httpx.Response(200, content=b"")
    assert err(await call(tabla="50902", filtros=OK, ultimos=2))["code"] == "NOT_FOUND"


async def test_table_5xx_is_upstream(net):
    net.overrides[TABLA_URL] = httpx.Response(503, text="<html>EVIL</html>")
    e = err(await call(tabla="50902", filtros=OK, ultimos=2))
    assert e["code"] == "UPSTREAM" and "EVIL" not in e["message"]


def keep(*idx, cod=None):
    def fn(body):
        out = [body[i] for i in idx]
        if cod:
            out[-1] = {**out[-1], "COD": cod}
        return out
    return fn


async def test_valid_filters_matching_nothing_is_not_found(net):
    def fn(b):  # Índice general/Índice + otra serie "Variación anual" de otro grupo
        other = next(s for s in b if any(m["Nombre"] == "Alimentos y bebidas no alcohólicas" for m in s["MetaData"])
                     and any(m["Nombre"] == "Variación anual" for m in s["MetaData"]))
        return [b[0], other]
    net.mutate(TABLA_URL, fn)
    e = err(await call(tabla="50902", filtros={GRUPO: "Índice general", TIPO: "Variación anual"}, ultimos=2))
    assert e["code"] == "NOT_FOUND"
    only_metadata(net)


async def test_more_than_cap_matches_is_rejected_after_valid_filters(net):
    e = err(await call(tabla="50902", filtros={TIPO: "Índice"}, ultimos=2))  # 13 grupos
    assert e["code"] == "INVALID_ARGUMENT" and "allowed" not in e
    only_metadata(net)


@pytest.mark.parametrize("fn", [
    lambda b: [1, 2],
    lambda b: {"x": 1},
    lambda b: b[0].update(MetaData="x"),
    lambda b: b[0].update(MetaData=[1]),
    lambda b: b[0]["MetaData"][0].update(FK_Variable="x"),
    lambda b: b[0]["MetaData"][0].update(FK_Variable=None),
    lambda b: b[0]["MetaData"][0].update(FK_Variable=True),
    lambda b: b[0]["MetaData"][0].update(FK_Variable=-1),
    lambda b: b[0]["MetaData"][0].update(FK_Variable="349/../x"),
    lambda b: b[0]["MetaData"][0].update(Nombre=5),
    lambda b: b[0].update(COD=5),
    lambda b: b[0].update(COD="../x"),
    lambda b: b[0].pop("COD"),
    lambda b: b[5].update(COD=None),  # una serie que no coincide también se valida
])
async def test_malformed_table_metadata_is_upstream_without_derived_requests(net, fn):
    net.mutate(TABLA_URL, lambda b: fn(b))
    e = err(await call(tabla="50902", filtros=OK, ultimos=2))
    assert e["code"] == "UPSTREAM"
    only_metadata(net)


@pytest.mark.parametrize("fn", [lambda b: [1], lambda b: b.update(Nombre=5), lambda b: b.pop("Nombre")])
async def test_malformed_variable_response_is_upstream(net, fn):
    net.mutate(f"{VAR_URL}762", lambda b: fn(b))
    e = err(await call(tabla="50902", filtros=OK, ultimos=2))
    assert e["code"] == "UPSTREAM"
    assert not any("DATOS_SERIE" in c for c in net.calls)


async def test_allowed_is_bounded_and_trimmed(net):
    def fn(b):
        return [{**b[0], "MetaData": [dict(m, Nombre=f"{i:03d}" + "x" * 150) if m["FK_Variable"] == 762 else m
                                       for m in b[0]["MetaData"]]} for i in range(250)]
    net.mutate(TABLA_URL, fn)
    e = err(await call(tabla="50902", filtros={GRUPO: "nope"}, ultimos=2))
    assert len(e["allowed"]) == 200 and all(len(a) <= 100 for a in e["allowed"])


async def test_multi_series_freshness_is_the_worst(net):
    net.mutate(TABLA_URL, keep(0, 0, cod="IPC290751"))
    r = await call(tabla="50902", filtros=OK, ultimos=2)
    assert not r.is_error
    obs = r.structured_content["observations"]
    assert [o["series"] for o in obs] == ["IPC251852"] * 2 + ["IPC290751"] * 2
    fresh = [(await call("ine_serie", cod=c, ultimos=2)).structured_content["freshness"]
             for c in ("IPC251852", "IPC290751")]
    rank = {"vigente": 0, "desactualizada": 1, "discontinuada": 2}
    assert len({f["status"] for f in fresh}) == 2  # el caso es significativo
    worst = max(fresh, key=lambda f: rank[f["status"]])
    assert r.structured_content["freshness"] == worst


async def test_variable_404_is_upstream_not_table_not_found(net):
    net.overrides[f"{VAR_URL}762"] = httpx.Response(404, text="<html>EVIL</html>")
    e = err(await call(tabla="50902", filtros=OK, ultimos=2))
    assert e["code"] == "UPSTREAM" and "EVIL" not in e["message"]


async def test_duplicate_series_entries_are_fetched_once(net):
    net.mutate(TABLA_URL, keep(0, 0))
    r = await call(tabla="50902", filtros=OK, ultimos=2)
    assert [o["period"] for o in r.structured_content["observations"]] == ["2025-11", "2025-12"]
