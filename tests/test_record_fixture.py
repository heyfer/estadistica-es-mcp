import json
from datetime import datetime, timezone

import httpx
import pytest

from record_fixture import main, slug

URL = "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC251852?nult=2"
BODY = {"COD": "IPC251852", "Data": [{"Valor": 1.5}]}


def run(tmp_path, url, handler):
    calls = []

    def h(req):
        calls.append(req)
        return handler(req)

    rc = main([url], out_dir=tmp_path, transport=httpx.MockTransport(h))
    return rc, calls


def test_slug():
    assert slug(URL) == "servicios_ine_es_wstempus_js_ES_DATOS_SERIE_IPC251852_nult_2"


def test_records_receipt_and_body(tmp_path):
    rc, _ = run(tmp_path, URL, lambda r: httpx.Response(
        200, json=BODY, headers={"ETag": '"abc"', "Last-Modified": "Wed, 01 Jan 2025 00:00:00 GMT"}))
    assert rc == 0
    d = json.loads((tmp_path / f"{slug(URL)}.json").read_text("utf-8"))
    assert d["url"] == URL and d["status"] == 200
    assert d["etag"] == '"abc"' and d["last_modified"] == "Wed, 01 Jan 2025 00:00:00 GMT"
    assert datetime.fromisoformat(d["retrieved_at"]).utcoffset() == timezone.utc.utcoffset(None)
    assert d["body"] == BODY


def test_missing_headers_are_null(tmp_path):
    rc, _ = run(tmp_path, URL, lambda r: httpx.Response(200, json=BODY))
    d = json.loads((tmp_path / f"{slug(URL)}.json").read_text("utf-8"))
    assert rc == 0 and d["etag"] is None and d["last_modified"] is None


def test_evil_host_rejected(tmp_path):
    rc, calls = run(tmp_path, "https://evil.example/x", lambda r: httpx.Response(200, json=BODY))
    assert rc == 1 and not calls and not list(tmp_path.iterdir())


def test_redirect_rejected(tmp_path):
    rc, _ = run(tmp_path, URL, lambda r: httpx.Response(302, headers={"Location": "https://evil.example/"}))
    assert rc == 1 and not list(tmp_path.iterdir())


def test_non_json_rejected(tmp_path):
    rc, _ = run(tmp_path, URL, lambda r: httpx.Response(200, text="<html>"))
    assert rc == 1 and not list(tmp_path.iterdir())


@pytest.mark.parametrize("content", [b"", b"  \n"])
def test_empty_200_records_null_body(tmp_path, content):
    rc, _ = run(tmp_path, URL, lambda r: httpx.Response(200, content=content))
    d = json.loads((tmp_path / f"{slug(URL)}.json").read_text("utf-8"))
    assert rc == 0 and d["body"] is None
