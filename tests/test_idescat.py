"""idescat_tabla y verify de recibos Idescat, contra respuestas reales grabadas el 2026-12-11 (D-07, D-10).

La fixture COM=99 está recortada (solo `link.related` y `note`); el resto es la respuesta tal cual.
"""
import asyncio
import json

import httpx
import pytest
from mcp.client import Client

from estadistica_es_mcp import server
from estadistica_es_mcp.receipt import IDESCAT_FIELDS, canonical_sha256

B = "https://api.idescat.cat/taules/v2/pmh/446/477"
URL = f"{B}/com/data?lang=es&COM=13&SEX=TOTAL&_LAST_=3"
URL_SEXOS = f"{B}/com/data?lang=es&COM=13&_LAST_=2"
URL_BAD_COM = f"{B}/com/data?lang=es&COM=99&SEX=TOTAL&_LAST_=3"
ARGS = {"estadistica": "pmh", "nodo": "446", "tabla": "477", "geo": "com"}
SERIES = "COM=13;SEX=TOTAL;CONCEPT=POP"


async def call(**kw):
    async with Client(server.mcp) as c:
        return await c.call_tool("idescat_tabla", {**ARGS, **kw})


def err(r):
    assert r.is_error
    prefix = "Error executing tool idescat_tabla: "
    assert r.content[0].text.startswith(prefix)
    return json.loads(r.content[0].text[len(prefix):])


async def test_barcelones_population_with_receipt(net):
    r = await call(filtros={"COM": "13", "SEX": "TOTAL"}, ultimos=3)
    assert not r.is_error
    sc = r.structured_content
    assert sc["table"] == "Población a 1 de enero. Por sexo. Comarcas y Aran"
    assert sc["source"] == "Idescat, a partir del Padrón continuo del INE." and sc["updated"] == "2026-12-07"
    obs = sc["observations"]
    assert [(o["period"], o["value"]) for o in obs] == [("2024", 2369316.0), ("2025", 2416005.0), ("2026", 2424755.0)]
    assert {o["series"] for o in obs} == {SERIES}
    assert obs[0]["label"] == "Barcelonès · total · población"
    assert obs[0]["unit"] == "POP" and obs[0]["status"] is None
    rc = obs[0]["receipt"]
    assert rc["source"] == "Idescat" and rc["url"] == URL and rc["updated"] == "2026-12-07"
    assert rc["sha256"] == canonical_sha256(obs, IDESCAT_FIELDS)
    assert net.calls == [URL]


async def test_unfiltered_dimension_gives_one_series_per_category():
    r = await call(filtros={"COM": "13"}, ultimos=2)
    obs = r.structured_content["observations"]
    assert len(obs) == 6
    assert {o["series"] for o in obs} == {f"COM=13;SEX={s};CONCEPT=POP" for s in ("M", "F", "TOTAL")}
    tot = {o["period"]: o["value"] for o in obs if o["series"].endswith("SEX=TOTAL;CONCEPT=POP")}
    assert tot == {"2025": 2416005.0, "2026": 2424755.0}


async def test_silently_ignored_filter_is_rejected_with_allowed():
    # La API devuelve 200 con las 44 comarcas si el código no existe: no debe colarse ninguna cifra.
    e = err(await call(filtros={"COM": "99", "SEX": "TOTAL"}, ultimos=3))
    assert e["code"] == "INVALID_ARGUMENT" and "13 (Barcelonès)" in e["allowed"]


async def test_unknown_dimension_is_rejected(net):
    u = f"{B}/com/data?lang=es&COM=13&FOO=1&SEX=TOTAL&_LAST_=3"
    net.overrides[u] = net.load(URL)
    e = err(await call(filtros={"COM": "13", "SEX": "TOTAL", "FOO": "1"}, ultimos=3))
    assert e["code"] == "INVALID_ARGUMENT" and set(e["allowed"]) == {"COM", "SEX", "CONCEPT"}


@pytest.mark.parametrize("kw,code", [
    ({"geo": "zzz", "filtros": {}, "ultimos": 3}, "NOT_FOUND"),
    ({"tabla": "99999", "filtros": {}, "ultimos": 3}, "NOT_FOUND"),
    ({"geo": "mun", "filtros": {}, "ultimos": 29}, "INVALID_ARGUMENT"),  # HTTP 416 real
])
async def test_api_errors(kw, code):
    assert err(await call(**kw))["code"] == code


@pytest.mark.parametrize("kw", [
    {"geo": "../x", "filtros": {}},
    {"geo": "com", "filtros": {"COM": "13,14"}},
    {"geo": "com", "filtros": {"_LAST_": "1"}},
    {"geo": "com", "filtros": {"lang": "ca"}},
    {"geo": "com", "filtros": {"COM": "13&x=1"}},
    {"geo": "com", "filtros": {}, "ultimos": 0},
    {"geo": "com", "filtros": {}, "ultimos": 121},
])
async def test_invalid_args_without_requests(net, kw):
    assert err(await call(**kw))["code"] == "INVALID_ARGUMENT" and net.calls == []


async def test_status_and_nulls_pass_through(net):
    def edit(b):
        b["status"] = {"2": "p"}
        b["value"][0] = None
    net.mutate(URL, edit)
    obs = (await call(filtros={"COM": "13", "SEX": "TOTAL"}, ultimos=3)).structured_content["observations"]
    assert [(o["period"], o["status"]) for o in obs] == [("2025", None), ("2026", "p")]


@pytest.mark.parametrize("edit", [
    lambda b: b["value"].__setitem__(0, "2369316"),
    lambda b: b["value"].pop(),
    lambda b: b.update(role={"geo": ["COM"]}),
    lambda b: b.update({"class": "error"}),
    lambda b: b["dimension"]["COM"]["category"].update(index=["1 3"]),
])
async def test_malformed_is_upstream(net, edit):
    net.mutate(URL, edit)
    assert err(await call(filtros={"COM": "13", "SEX": "TOTAL"}, ultimos=3))["code"] == "UPSTREAM"


# --- verify ---------------------------------------------------------------------------------------

def make_receipt(tmp_path, edit=None, filtros=None, ultimos=3):
    data = asyncio.run(call(filtros=filtros or {"COM": "13", "SEX": "TOTAL"}, ultimos=ultimos)).structured_content
    if edit:
        edit(data)
    p = tmp_path / "recibo.json"
    p.write_text(json.dumps(data), "utf-8")
    return p


def run(capsys, *argv):
    code = server.main(["verify", *map(str, argv)])
    cap = capsys.readouterr()
    return code, (json.loads(cap.out) if cap.out else None), cap.err


def test_verify_match(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 0 and out["result"] == "MATCH" and out["url"] == URL
    assert out["receipt_updated"] == out["updated"] == "2026-12-07"
    assert net.calls == [URL]


def test_verify_multi_series_match(tmp_path, capsys):
    assert run(capsys, make_receipt(tmp_path, filtros={"COM": "13"}, ultimos=2))[0] == 0


@pytest.mark.parametrize("fn,change", [
    (lambda b: b["value"].__setitem__(1, 2416100), {"receipt": {"value": 2416005.0}, "now": {"value": 2416100.0}}),
    (lambda b: b.update(status={"1": "p"}), {"receipt": {"status": None}, "now": {"status": "p"}}),
])
def test_verify_revised_reports_change_and_new_update_date(tmp_path, capsys, net, fn, change):
    p = make_receipt(tmp_path)
    net.mutate(URL, lambda b: (fn(b), b.update(updated="2027-01-15")) and None)
    code, out, _ = run(capsys, p)
    assert code == 1 and out["result"] == "REVISED"
    assert out["changed"] == [{"series": SERIES, "period": "2025", **change}]
    assert out["receipt_updated"] == "2026-12-07" and out["updated"] == "2027-01-15"


def test_verify_gone_when_value_disappears(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    net.mutate(URL, lambda b: b["value"].__setitem__(0, None))
    code, out, _ = run(capsys, p)
    assert code == 2 and out["missing"] == [f"{SERIES}@2024"]


def test_verify_5xx_is_error(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    net.overrides[URL] = httpx.Response(503, text="x")
    code, out, err_ = run(capsys, p)
    assert code == 4 and out["result"] == "ERROR" and "UPSTREAM" in err_


def _forge(url=None, series=None, value=None):
    def edit(d):
        for o in d["observations"]:
            if url:
                o["receipt"]["url"] = url
            if series:
                o["series"] = series
        if value:
            d["observations"][0]["value"] = value
        if series:  # el atacante recalcula el hash: la integridad no basta
            h = canonical_sha256(d["observations"], IDESCAT_FIELDS)
            for o in d["observations"]:
                o["receipt"]["sha256"] = h
    return edit


@pytest.mark.parametrize("edit", [
    _forge(value=1.0),  # manipulado sin recalcular el hash
    _forge(url="https://evil.example/taules/v2/pmh/446/477/com/data?lang=es&COM=13&SEX=TOTAL&_LAST_=3"),
    _forge(url=URL.replace("&_LAST_=3", "&_LAST_=999")),
    _forge(url=f"{B}/com/data?lang=es&SEX=TOTAL&COM=13&_LAST_=3"),  # no canónica
    _forge(url=f"{B}/com/data?lang=es&COM=14&SEX=TOTAL&_LAST_=3"),  # otra comarca
    _forge(series="COM=14;SEX=TOTAL;CONCEPT=POP"),
])
def test_verify_untrusted_receipt_is_invalid_without_requests(tmp_path, capsys, net, edit):
    p = make_receipt(tmp_path, edit)
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 3 and out["result"] == "INVALID" and net.calls == []
