"""Notario: verify sobre respuestas de los MCP oficiales del INE (es-ine/mcp) y de Idescat.

INE: cuerpo real grabado (DATOS_TABLA/50902). Idescat: respuesta real grabada el 2026-12-11
(pmh/446/477, Barcelonès, 3 últimos años) y, para los casos de forma (índices en objeto,
valores dispersos, status), un dataset sintético con la forma de la OpenAPI de tablas v2.
"""
import json

import httpx
import pytest

from estadistica_es_mcp import server
from estadistica_es_mcp.notary import jcs_sha256

INE_URL = "https://servicios.ine.es/wstempus/js/ES/DATOS_TABLA/50902?nult=1&tip=A"
REBUILT_URL = "https://servicios.ine.es/wstempus/js/ES/DATOS_TABLA/50902?tv=3%3A84&nult=1&det=2&tip=A"
IDESCAT_REAL_URL = "https://api.idescat.cat/taules/v2/pmh/446/477/com/data?lang=es&COM=13&SEX=TOTAL&_LAST_=3"
IDESCAT_URL = "https://api.idescat.cat/taules/v2/censph/10/5975/com/data?lang=en&COM=01,02&SEX=F,M&YEAR=2021"


def ine_item(net, receipt=True):
    body = net.load(INE_URL)["body"][:3]
    item = {"table_id": "50902", "applied_filters": ["3:84"],
            "applied_period": "latest available data (nult=1 applied automatically: no period indicated)",
            "source": {"table": {"id": "50902"}}, "results": body}
    if receipt:
        item["receipt"] = {"version": "1", "api_url": INE_URL, "retrieved_at": "2026-12-04T11:09:12Z",
                           "sha256": jcs_sha256(body), "revision": {"status": "first_seen"}}
    return item


def serve(net, url, body):
    net.overrides[url] = {"status": 200, "etag": None, "last_modified": None, "body": body}


def ine_doc(*items):
    return {"total_requests_processed": len(items), "response_reminder": "x", "results": list(items)}


def dataset(values=(172, 22207, 180, 21000), status=None, updated="2024-05-10T09:00:00+02:00"):
    ds = {"version": "2.0", "class": "dataset", "href": IDESCAT_URL, "label": "Population", "updated": updated,
          "id": ["YEAR", "COM", "SEX"], "size": [1, 2, 2],
          "dimension": {"YEAR": {"category": {"label": {"2021": "2021"}}},
                        "COM": {"category": {"index": ["01", "02"]}},
                        "SEX": {"category": {"index": {"F": 0, "M": 1}}}},
          "value": list(values)}
    if status is not None:
        ds["status"] = status
    return ds


def run(tmp_path, capsys, doc):
    p = tmp_path / "respuesta.json"
    p.write_text(json.dumps(doc), "utf-8")
    code = server.main(["verify", str(p)])
    cap = capsys.readouterr()
    return code, (json.loads(cap.out) if cap.out else None), cap.err


# ---------------------------------------------------------------- MCP del INE


def test_ine_receipt_match(tmp_path, capsys, net):
    code, out, _ = run(tmp_path, capsys, ine_doc(ine_item(net)))
    assert code == 0 and out["result"] == "MATCH" and out["source"] == "ine-mcp"
    item = out["items"][0]
    assert item["url"] == INE_URL and item["url_reconstructed"] is False
    assert item["receipt_retrieved_at"] == "2026-12-04T11:09:12Z"
    assert item["identical_response"] is False  # el recibo cubre 3 series; la API devuelve 52
    assert net.calls == [INE_URL]


def test_ine_identical_response(tmp_path, capsys, net):
    item = ine_item(net)
    body = net.load(INE_URL)["body"]
    item["results"], item["receipt"]["sha256"] = body, jcs_sha256(body)
    code, out, _ = run(tmp_path, capsys, ine_doc(item))
    assert code == 0 and out["items"][0]["identical_response"] is True


def test_ine_revised(tmp_path, capsys, net):
    net.mutate(INE_URL, lambda b: b[1]["Data"][0].update(Valor=0.4))
    code, out, _ = run(tmp_path, capsys, ine_doc(ine_item(net)))
    assert code == 1 and out["result"] == "REVISED"
    assert out["items"][0]["changed"] == [{"series": "IPC251855", "period": "2025-12-01T00:00:00.000+01:00",
                                           "receipt": {"Valor": 0.3}, "now": {"Valor": 0.4}}]


def test_ine_data_type_change_is_a_revision(tmp_path, capsys, net):
    net.mutate(INE_URL, lambda b: b[0]["Data"][0].update(T3_TipoDato="Provisional"))
    code, out, _ = run(tmp_path, capsys, ine_doc(ine_item(net)))
    assert code == 1 and out["items"][0]["changed"][0]["now"] == {"T3_TipoDato": "Provisional"}


def test_ine_tampered_results_are_invalid(tmp_path, capsys, net):
    item = ine_item(net)
    item["results"][0]["Data"][0]["Valor"] = 999.0
    code, out, err = run(tmp_path, capsys, ine_doc(item))
    assert code == 3 and out["result"] == "INVALID" and "manipulados" in err
    assert net.calls == []


@pytest.mark.parametrize("url", [
    "https://evil.example/wstempus/js/ES/DATOS_TABLA/50902?nult=1",
    "http://servicios.ine.es/wstempus/js/ES/DATOS_TABLA/50902?nult=1",
    "https://servicios.ine.es/wstempus/js/ES/DATOS_TABLA/99999?nult=1",  # otra tabla
    "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC251852?nult=1",
])
def test_ine_untrusted_url_is_invalid_and_never_fetched(tmp_path, capsys, net, url):
    item = ine_item(net)
    item["receipt"]["api_url"] = url
    assert run(tmp_path, capsys, ine_doc(item))[0] == 3
    assert net.calls == []


def test_ine_without_receipt_rebuilds_the_url(tmp_path, capsys, net):
    serve(net, REBUILT_URL, net.load(INE_URL)["body"])
    code, out, _ = run(tmp_path, capsys, ine_doc(ine_item(net, receipt=False)))
    assert code == 0 and out["items"][0]["url"] == REBUILT_URL
    assert out["items"][0]["url_reconstructed"] is True and out["items"][0]["identical_response"] is None


def test_ine_rebuilds_date_periods(tmp_path, capsys, net):
    item = ine_item(net, receipt=False)
    item["applied_period"] = "date=20250101:20251231"
    url = REBUILT_URL.replace("nult=1", "date=20250101%3A20251231")
    serve(net, url, net.load(INE_URL)["body"])
    assert run(tmp_path, capsys, ine_doc(item))[0] == 0 and net.calls == [url]


def test_ine_gone(tmp_path, capsys, net):
    net.overrides[INE_URL] = httpx.Response(404, text="x")
    code, out, _ = run(tmp_path, capsys, ine_doc(ine_item(net)))
    assert code == 2 and out["result"] == "GONE"


def test_ine_missing_period_is_gone(tmp_path, capsys, net):
    net.mutate(INE_URL, lambda b: b[2].update(Data=[]))
    code, out, _ = run(tmp_path, capsys, ine_doc(ine_item(net)))
    assert code == 2 and len(out["items"][0]["missing"]) == 1


def test_ine_upstream_error(tmp_path, capsys, net):
    net.overrides[INE_URL] = httpx.Response(503, text="x")
    code, out, _ = run(tmp_path, capsys, ine_doc(ine_item(net)))
    assert code == 4 and out["result"] == "ERROR"


def test_ine_worst_result_wins_and_blocked_requests_are_skipped(tmp_path, capsys, net):
    serve(net, REBUILT_URL, net.load(INE_URL)["body"])
    net.mutate(INE_URL, lambda b: b[1]["Data"][0].update(Valor=0.4))
    doc = ine_doc(ine_item(net, receipt=False), ine_item(net), {"table_id": "1", "error": "BLOCKED: x"})
    code, out, _ = run(tmp_path, capsys, doc)
    assert code == 1 and [i["result"] for i in out["items"]] == ["MATCH", "REVISED"]


def test_mcp_call_tool_result_wrapper(tmp_path, capsys, net):
    wrapped = {"content": [{"type": "text", "text": json.dumps(ine_doc(ine_item(net)))}], "isError": False}
    assert run(tmp_path, capsys, wrapped)[0] == 0


# ------------------------------------------------------------- MCP de Idescat


def test_idescat_real_response_match(tmp_path, capsys, net):
    code, out, _ = run(tmp_path, capsys, net.load(IDESCAT_REAL_URL)["body"])
    assert code == 0 and out["items"][0]["url"] == IDESCAT_REAL_URL
    assert out["items"][0]["receipt_updated"] == "2026-12-07"
    assert net.calls == [IDESCAT_REAL_URL]


def test_idescat_real_response_revised(tmp_path, capsys, net):
    original = net.load(IDESCAT_REAL_URL)["body"]
    net.mutate(IDESCAT_REAL_URL, lambda b: b.update(value=[2369316, 2416005, 2425000], updated="2027-01-15"))
    code, out, _ = run(tmp_path, capsys, original)
    item = out["items"][0]
    assert code == 1 and item["updated"] == "2027-01-15"
    assert item["changed"] == [{"cell": {"YEAR": "2026", "COM": "13", "SEX": "TOTAL", "CONCEPT": "POP"},
                                "receipt": {"value": 2424755}, "now": {"value": 2425000}}]


def test_idescat_match(tmp_path, capsys, net):
    serve(net, IDESCAT_URL, dataset())
    code, out, _ = run(tmp_path, capsys, dataset())
    assert code == 0 and out["source"] == "idescat-mcp"
    item = out["items"][0]
    assert item["url"] == IDESCAT_URL and item["receipt_updated"] == item["updated"]
    assert net.calls == [IDESCAT_URL]


def test_idescat_revised_value_reports_the_cell(tmp_path, capsys, net):
    serve(net, IDESCAT_URL, dataset(values=(172, 22207, 181, 21000), updated="2025-05-10T09:00:00+02:00"))
    code, out, _ = run(tmp_path, capsys, dataset())
    item = out["items"][0]
    assert code == 1 and item["changed"] == [{"cell": {"YEAR": "2021", "COM": "02", "SEX": "F"},
                                              "receipt": {"value": 180}, "now": {"value": 181}}]
    assert item["receipt_updated"] != item["updated"]


def test_idescat_status_change_is_a_revision(tmp_path, capsys, net):
    serve(net, IDESCAT_URL, dataset(status={"0": "p"}))
    code, out, _ = run(tmp_path, capsys, dataset())
    assert code == 1 and out["items"][0]["changed"][0]["now"] == {"status": "p"}


def test_idescat_sparse_values(tmp_path, capsys, net):
    sparse = dataset()
    sparse["value"] = {"0": 172, "3": 21000}
    serve(net, IDESCAT_URL, dataset())
    assert run(tmp_path, capsys, sparse)[0] == 0


def test_idescat_missing_cell_is_gone(tmp_path, capsys, net):
    fresh = dataset(values=(172, 22207))
    fresh["size"] = [1, 1, 2]
    fresh["dimension"]["COM"]["category"]["index"] = ["01"]
    serve(net, IDESCAT_URL, fresh)
    code, out, _ = run(tmp_path, capsys, dataset())
    assert code == 2 and {"YEAR": "2021", "COM": "02", "SEX": "M"} in out["items"][0]["missing"]


@pytest.mark.parametrize("href", [
    "https://evil.example/taules/v2/censph/10/5975/com/data",
    "https://api.idescat.cat/emex/v1/dades.json",
    None,
])
def test_idescat_untrusted_href(tmp_path, capsys, net, href):
    ds = dataset()
    ds["href"] = href
    assert run(tmp_path, capsys, ds)[0] == 3 and net.calls == []


@pytest.mark.parametrize("edit", [
    lambda d: d.update(value=[1, 2, 3]),  # menos celdas que size
    lambda d: d.update(value=[True, 1, 2, 3]),
    lambda d: d.update(size=[1, 2, 3]),
    lambda d: d["dimension"]["SEX"]["category"].update(index={"F": 0, "M": 7}),
    lambda d: d.update(size=[10_000, 10_000, 10]),
])
def test_idescat_malformed_dataset_is_invalid(tmp_path, capsys, net, edit):
    ds = dataset()
    edit(ds)
    assert run(tmp_path, capsys, ds)[0] == 3 and net.calls == []


def test_unknown_document_is_invalid(tmp_path, capsys, net):
    assert run(tmp_path, capsys, {"foo": 1})[0] == 3
    assert run(tmp_path, capsys, [1, 2])[0] == 3


def test_own_receipt_inside_a_call_tool_result_still_uses_the_receipt_path(tmp_path, capsys, net):
    wrapped = {"structuredContent": {"observations": []}, "content": []}
    code, _, err = run(tmp_path, capsys, wrapped)
    assert code == 3 and "inconsistente" in err
