"""CLI verify en proceso vía server.main(argv) (D-07, D-16). Síncrono: verify usa asyncio.run."""
import asyncio
import json

import httpx
import pytest
from conftest import CAL_URL, CLASIF_URL, DATOS_URL, NOT_FOUND_URL, SERIE_URL
from mcp.client import Client

import hostile
from estadistica_es_mcp import server, verify
from estadistica_es_mcp.receipt import canonical_sha256


def make_receipt(tmp_path, edit=None, ultimos=2):
    async def go():
        async with Client(server.mcp) as c:
            return (await c.call_tool("ine_serie", {"cod": "IPC251852", "ultimos": ultimos})).structured_content
    data = asyncio.run(go())
    if edit:
        edit(data)
    p = tmp_path / "recibo.json"
    p.write_text(json.dumps(data), "utf-8")
    return p


def run(capsys, *argv):
    code = server.main(["verify", *map(str, argv)])
    cap = capsys.readouterr()
    return code, (json.loads(cap.out) if cap.out else None), cap.err


def test_match(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 0 and out["result"] == "MATCH" and out["changed"] == [] and out["missing"] == []
    assert out["url"] == DATOS_URL
    assert net.calls == [SERIE_URL, DATOS_URL]


def test_match_without_freshness_endpoints(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    for u in (CLASIF_URL, CAL_URL):
        net.overrides[u] = httpx.Response(503, text="x")
    assert run(capsys, p)[0] == 0


@pytest.mark.parametrize("fn,period,receipt,now", [
    (lambda b: b["Data"][1].update(Valor=120.5), "2025-12", {"value": 119.942}, {"value": 120.5}),
    (lambda b: b["Data"][1].update(FK_TipoDato=2), "2025-12", {"data_type": "1"}, {"data_type": "2"}),
    (lambda b: b.update(FK_Unidad=999), "2025-11", {"unit": "133"}, {"unit": "999"}),
])
def test_revised(tmp_path, capsys, net, fn, period, receipt, now):
    p = make_receipt(tmp_path)
    net.mutate(DATOS_URL, fn)
    code, out, _ = run(capsys, p)
    assert code == 1 and out["result"] == "REVISED"
    assert out["changed"][0] == {"period": period, "receipt": receipt, "now": now}


@pytest.mark.parametrize("setup", [
    lambda net: net.overrides.__setitem__(DATOS_URL, httpx.Response(404, text="x")),
    lambda net: net.overrides.__setitem__(SERIE_URL, httpx.Response(404, text="x")),
    lambda net: net.overrides.__setitem__(SERIE_URL, net.load(NOT_FOUND_URL)),
])
def test_gone(tmp_path, capsys, net, setup):
    p = make_receipt(tmp_path)
    setup(net)
    code, out, _ = run(capsys, p)
    assert code == 2 and out["result"] == "GONE"


def test_gone_period_missing(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    net.mutate(DATOS_URL, lambda b: b.update(Data=b["Data"][1:]))
    code, out, _ = run(capsys, p)
    assert code == 2 and out["result"] == "GONE" and out["missing"] == ["2025-11"]


def test_5xx_is_error(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    net.overrides[DATOS_URL] = httpx.Response(503, text="x")
    net.sleeps.clear()
    code, out, err = run(capsys, p)
    assert code == 4 and out["result"] == "ERROR" and out["url"] == DATOS_URL and "UPSTREAM" in err and [s for s in net.sleeps if s >= 0.5] == [0.5, 1, 2]  # sin los huecos del throttle


def test_confidential_on_refetch_is_error(tmp_path, capsys, net):
    p = make_receipt(tmp_path)
    net.mutate(DATOS_URL, lambda b: b["Data"][0].update(Secreto=True))
    code, out, err = run(capsys, p)
    assert code == 4 and out["result"] == "ERROR" and "CONFIDENTIAL" in err


def test_tampered_file_is_invalid_without_requests(tmp_path, capsys, net):
    p = make_receipt(tmp_path, lambda d: d["observations"][0].update(value=1.0))
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 3 and out["result"] == "INVALID" and net.calls == []


def _retarget(url=None, series=None, mixed=False):
    def edit(d):
        for o in d["observations"]:
            if url:
                o["receipt"]["url"] = url
            if series:
                o["series"] = series
        if series:  # el atacante recalcula el hash: la integridad no basta
            d["observations"][0]["receipt"]["sha256"] = None
            rows = [{k: o[k] for k in ("series", "period", "value", "unit", "data_type")} for o in d["observations"]]
            for o in d["observations"]:
                o["receipt"]["sha256"] = canonical_sha256(rows)
        if mixed:
            d["observations"][1]["receipt"]["etag"] = "otro"
    return edit


GOOD = DATOS_URL.split("?")[0]


@pytest.mark.parametrize("edit", [
    _retarget(url="https://evil.example/wstempus/js/ES/DATOS_SERIE/IPC251852?nult=2"),
    _retarget(url=SERIE_URL),
    _retarget(url=GOOD + "?nult=999"),
    _retarget(url="https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/../x?nult=2"),
    _retarget(url=GOOD + "?nult=٢"),
    _retarget(series="IPC290751"),
    _retarget(mixed=True),
])
def test_untrusted_receipt_is_invalid_without_requests(tmp_path, capsys, net, edit):
    p = make_receipt(tmp_path, edit)
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 3 and out["result"] == "INVALID" and net.calls == []


def test_usage_errors(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{", "utf-8")
    for argv in (["verify", str(tmp_path / "nope.json")], ["verify", str(bad)], ["verify"],
                 ["verify", "a", "b"], ["frobnicate"]):
        assert server.main(argv) == 3
        cap = capsys.readouterr()
        assert cap.err and json.loads(cap.out)["result"] == "INVALID"


def _verify_raw(tmp_path, capsys, raw):
    p = tmp_path / "hostil.json"
    p.write_bytes(raw)
    return run(capsys, p)


_BODIES = hostile.COMMON + hostile.JSON_ONLY


@pytest.mark.parametrize("raw", [r for _, r in _BODIES], ids=[i for i, _ in _BODIES])
def test_hostile_body_is_invalid_without_requests(tmp_path, capsys, net, raw):
    code, out, _ = _verify_raw(tmp_path, capsys, raw)
    assert code == 3 and out["result"] == "INVALID" and net.calls == []


def test_oversized_file_is_invalid_without_requests(tmp_path, capsys, net):
    good = make_receipt(tmp_path).read_bytes()  # válido: solo el límite de tamaño lo rechaza
    net.calls.clear()
    code, out, _ = _verify_raw(tmp_path, capsys, hostile.oversized(verify.MAX_BYTES, good))
    assert code == 3 and out["result"] == "INVALID" and net.calls == []


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_value_is_invalid_without_requests(tmp_path, capsys, net, value):
    p = make_receipt(tmp_path, lambda d: d["observations"][0].update(value=value))
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 3 and out["result"] == "INVALID" and net.calls == []


_PATHS = [("observations", 0, k) for k in ("series", "period", "value", "unit", "data_type", "receipt")]
_PATHS += [("observations",)]


@pytest.mark.parametrize("wrong", [v for _, v in hostile.WRONG_TYPES], ids=[i for i, _ in hostile.WRONG_TYPES])
@pytest.mark.parametrize("path", _PATHS, ids=["/".join(map(str, p)) for p in _PATHS])
def test_wrong_type_field_is_invalid_without_requests(tmp_path, capsys, net, path, wrong):
    if (path[-1], type(wrong)) in (("value", int), ("data_type", type(None))):  # type: True == 1
        pytest.skip("válido por esquema: value admite int; data_type admite null")
    def edit(top):
        d = top
        for k in path[:-1]:
            d = d[k]
        d[path[-1]] = wrong
        try:  # hash recalculado: solo la validación de tipos puede rechazarlo
            obs = top["observations"]
            h = canonical_sha256([{k: o[k] for k in ("series", "period", "value", "unit", "data_type")} for o in obs])
            for o in obs:
                o["receipt"]["sha256"] = h
        except (TypeError, KeyError, AttributeError):
            pass  # forma rota (p. ej. receipt sustituido): no hay hash que recalcular
    p = make_receipt(tmp_path, edit)
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 3 and out["result"] == "INVALID" and net.calls == []


def test_bool_value_with_matching_hash_is_invalid(tmp_path, capsys, net):
    # el hash se calcula sobre 1.0, como lo vería un modelo laxo que convierte true ⇒ 1.0
    def edit(top):
        o = top["observations"][0]
        rows = [{k: x[k] for k in ("series", "period", "value", "unit", "data_type")} for x in top["observations"]]
        rows[0]["value"] = 1.0
        o["value"] = True
        for x in top["observations"]:
            x["receipt"]["sha256"] = canonical_sha256(rows)
    p = make_receipt(tmp_path, edit)
    net.calls.clear()
    code, out, _ = run(capsys, p)
    assert code == 3 and out["result"] == "INVALID" and net.calls == []


def test_verify_does_not_start_server(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(server.mcp, "run", lambda *a, **k: pytest.fail("server started"))
    assert run(capsys, make_receipt(tmp_path))[0] == 0


def test_no_args_runs_server(monkeypatch):
    called = []
    monkeypatch.setattr(server.mcp, "run", lambda *a, **k: called.append(1))
    server.main([])
    assert called == [1]
