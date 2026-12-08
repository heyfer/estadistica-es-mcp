"""Transport simulado: sirve fixtures grabadas (D-07, D-10) y reloj falso."""
import copy
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from record_fixture import slug

from estadistica_es_mcp import freshness, http

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://servicios.ine.es/wstempus/js/ES"
SERIE_URL = f"{BASE}/SERIE/IPC251852"
DATOS_URL = f"{BASE}/DATOS_SERIE/IPC251852?nult=2"
NOT_FOUND_URL = f"{BASE}/SERIE/XXX000000"
CLASIF_URL = f"{BASE}/CLASIFICACIONES_OPERACION/25"
CAL_URL = f"{BASE}/PUBLICACIONFECHA_PUBLICACION/8"
SERIE_NEW_URL = f"{BASE}/SERIE/IPC290751"
DATOS_NEW_URL = f"{BASE}/DATOS_SERIE/IPC290751?nult=2"


class Net:
    def __init__(self):
        self.calls: list[str] = []
        self.times: list[float] = []
        self.now = 1000.0
        self.sleeps: list[float] = []
        self.overrides: dict[str, dict | httpx.Response] = {}

    def load(self, url: str) -> dict:
        path = FIXTURES / f"{slug(url)}.json"
        if not path.exists():
            pytest.fail(f"no fixture for {url}")
        return json.loads(path.read_text("utf-8"))

    def mutate(self, url: str, fn) -> None:
        """D-10: copia en memoria de una fixture real con un campo cambiado."""
        fx = copy.deepcopy(self.load(url))
        new = fn(fx["body"])
        if new is not None:  # fn puede devolver un cuerpo de otra forma
            fx["body"] = new
        self.overrides[url] = fx

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls.append(url)
        self.times.append(self.now)
        fx = self.overrides.get(url) or self.load(url)
        if isinstance(fx, Exception):
            raise fx
        if isinstance(fx, httpx.Response):
            return fx
        headers = {k: v for k, v in (("etag", fx["etag"]), ("last-modified", fx["last_modified"])) if v}
        if fx["body"] is None:
            return httpx.Response(fx["status"], content=b"", headers=headers)
        return httpx.Response(fx["status"], json=fx["body"], headers=headers)


@pytest.fixture(autouse=True)
def net(request, monkeypatch):
    n = Net()
    if request.node.get_closest_marker("live"):  # T3.2: transporte, throttle y fecha reales
        http.reset()
        return n

    async def fake_sleep(s):
        n.sleeps.append(s)
        n.now += s

    monkeypatch.setattr(http, "transport", httpx.MockTransport(n.handle))
    monkeypatch.setattr(http, "sleep", fake_sleep)
    monkeypatch.setattr(http, "monotonic", lambda: n.now)
    http.reset()
    return n


@pytest.fixture(autouse=True)
def clock(request, monkeypatch):
    """Reloj fijo (2026-12-01) para que los tests no dependan de la fecha real; devuelve el setter."""
    now = [date(2026, 12, 1)]
    if request.node.get_closest_marker("live"):
        return lambda d: now.__setitem__(0, d)
    monkeypatch.setattr(freshness, "today", lambda: now[0])
    return lambda d: now.__setitem__(0, d)
