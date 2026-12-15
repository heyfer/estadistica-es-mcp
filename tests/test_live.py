"""T3.2: contrato contra el INE real (`pytest -m live`, nocturno). No auto-arregla fixtures."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import BASE, DATOS_NEW_URL, FIXTURES, NOT_FOUND_URL, SERIE_NEW_URL
from mcp.client import Client
from record_fixture import slug

from estadistica_es_mcp import http
from estadistica_es_mcp.server import mcp

CACHE = "https://servicios.ine.es/wstempus/jsCache/ES"


def shape(x):
    if isinstance(x, dict):
        return {k: shape(v) for k, v in x.items()}
    if isinstance(x, list):
        # shortcut: listas comparan solo el primer elemento; ampliar si el INE mezcla formas
        return [shape(x[0])] if x else []
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return "number"
    return None if x is None else type(x).__name__


NULLABLE = {"FechaRef_fin"}  # D-13: el INE manda "null" (texto) o null real


def assert_compatible(recorded, live, path="$"):
    """Toda clave grabada existe en vivo con forma compatible; claves nuevas permitidas."""
    if recorded is None or (live is None and path.rsplit(".", 1)[-1] in NULLABLE):
        return  # null grabado encaja con cualquier forma
    if isinstance(recorded, dict):
        assert isinstance(live, dict), f"{path}: esperaba objeto, hay {live!r:.40}"
        for k, v in recorded.items():
            assert k in live, f"{path}.{k}: falta en vivo"
            assert_compatible(v, live[k], f"{path}.{k}")
    elif isinstance(recorded, list):
        assert isinstance(live, list), f"{path}: esperaba lista"
        if recorded and live:
            assert_compatible(recorded[0], live[0], f"{path}[0]")
    else:
        assert recorded == live, f"{path}: forma {recorded!r} != {live!r}"


def _fixture(url):
    return json.loads((FIXTURES / f"{slug(url)}.json").read_text("utf-8"))


# --- autocomprobación offline (corre en CI normal) ---

def test_selfcheck_nullable_only_where_documented():
    assert_compatible({"FechaRef_fin": "str"}, {"FechaRef_fin": None})
    with pytest.raises(AssertionError):
        assert_compatible({"Valor": "number"}, {"Valor": None})


def test_selfcheck_detects_drift():
    fx = shape(_fixture(DATOS_NEW_URL)["body"])
    assert_compatible(fx, fx)
    missing = _fixture(DATOS_NEW_URL)["body"]
    del missing["Data"][0]["Valor"]
    with pytest.raises(AssertionError):
        assert_compatible(shape(_fixture(DATOS_NEW_URL)["body"]), shape(missing))
    retyped = _fixture(DATOS_NEW_URL)["body"]
    retyped["Data"][0]["Valor"] = "1,5"
    with pytest.raises(AssertionError):
        assert_compatible(shape(_fixture(DATOS_NEW_URL)["body"]), shape(retyped))


# --- live ---

SHAPE_URLS = [
    f"{BASE}/OPERACIONES_DISPONIBLES",
    f"{BASE}/DATOS_SERIE/IPC251852?nult=2",
    f"{BASE}/DATOS_TABLA/50902?nult=1&tip=A",  # contraste de Fuentes de datos; el servidor no lo usa
    SERIE_NEW_URL,
    DATOS_NEW_URL,
    f"{BASE}/CLASIFICACIONES_OPERACION/25",
    f"{BASE}/PUBLICACIONFECHA_PUBLICACION/8",
    f"{BASE}/TABLAS_OPERACION/IPC",
    f"{CACHE}/SERIES_TABLA/50902?tip=M",
    f"{CACHE}/SERIES_TABLA/24077",  # sin query: la usa ine_buscar_series
    f"{BASE}/VARIABLE/3",
    f"{BASE}/VARIABLE/349",
    f"{BASE}/VARIABLE/762",
]


@pytest.mark.live
@pytest.mark.parametrize("url", SHAPE_URLS)
async def test_live_shape(url):
    body, *_ = await http.get_json(url)
    assert_compatible(shape(_fixture(url)["body"]), shape(body))


async def _call(name, args):
    async with Client(mcp) as client:
        return await client.call_tool(name, args)


@pytest.mark.live
async def test_live_ine_serie_receipt():
    r = await _call("ine_serie", {"cod": "IPC290751", "ultimos": 2})
    assert not r.is_error, r.content
    obs = r.structured_content["observations"]
    assert len(obs) == 2
    rc = obs[0]["receipt"]
    assert rc["url"] == DATOS_NEW_URL
    assert len(rc["sha256"]) == 64 and int(rc["sha256"], 16) >= 0
    assert r.structured_content["freshness"]["status"] in {"vigente", "desactualizada"}
    got = datetime.fromisoformat(rc["retrieved_at"])
    assert datetime.now(timezone.utc) - got < timedelta(minutes=10)
    v = await _call("variacion", {"a": obs[0], "b": obs[1]})
    assert not v.is_error, v.content


@pytest.mark.live
async def test_live_discontinued_series():
    r = await _call("ine_serie", {"cod": "IPC251852", "ultimos": 2})
    assert not r.is_error, r.content
    assert r.structured_content["freshness"]["status"] == "discontinuada"


@pytest.mark.live
async def test_live_ine_tabla():
    r = await _call("ine_tabla", {"tabla": "50902", "ultimos": 2,
                                  "filtros": {"Grupos ECOICOP": "Índice general", "Tipo de dato": "Índice"}})
    assert not r.is_error, r.content
    assert {o["series"] for o in r.structured_content["observations"]} == {"IPC251852"}


@pytest.mark.live
async def test_live_buscar_operaciones():
    r = await _call("ine_buscar_operaciones", {"texto": "precios consumo"})
    assert not r.is_error, r.content
    assert "IPC" in [o["codigo"] for o in r.structured_content["result"]]


# --- trampas vigentes (Fuentes, Trampas 7-8) ---

@pytest.mark.live
async def test_live_trap_datos_inexistente_is_500():
    with pytest.raises(http.UpstreamError) as e:  # 4 intentos, ~3,5 s de espera (RN-07)
        await http.get_json(f"{BASE}/DATOS_SERIE/XXX000000?nult=1")  # sin nult el INE da 404
    assert e.value.status == 500


@pytest.mark.live
async def test_live_trap_serie_inexistente_is_empty_200():
    body, *_ = await http.get_json(NOT_FOUND_URL)
    assert body is None


@pytest.mark.live
async def test_live_trap_series_tabla_redirects_301():
    with pytest.raises(http.UpstreamError) as e:  # prueba que no se siguen redirecciones
        await http.get_json("https://servicios.ine.es/wstempus/js/ES/SERIES_TABLA/50902?tip=M")
    assert e.value.status == 301


# --- Idescat ---

IDESCAT_URL = "https://api.idescat.cat/taules/v2/pmh/446/477/com/data?lang=es&COM=13&SEX=TOTAL&_LAST_=3"


@pytest.mark.live
async def test_live_idescat_shape():
    body, *_ = await http.get_json(IDESCAT_URL)
    assert_compatible(shape(_fixture(IDESCAT_URL)["body"]), shape(body))


@pytest.mark.live
async def test_live_idescat_tabla_receipt():
    r = await _call("idescat_tabla", {"estadistica": "pmh", "nodo": "446", "tabla": "477", "geo": "com",
                                      "filtros": {"COM": "13", "SEX": "TOTAL"}, "ultimos": 3})
    assert not r.is_error, r.content
    rc = r.structured_content["observations"][0]["receipt"]
    assert rc["url"] == IDESCAT_URL and len(rc["sha256"]) == 64 and rc["updated"]


@pytest.mark.live
async def test_live_idescat_trap_unknown_code_is_silently_ignored():
    # Si Idescat empieza a rechazar códigos desconocidos, la comprobación de filtros sigue valiendo, pero hay que saberlo.
    body, *_ = await http.get_json(IDESCAT_URL.replace("COM=13", "COM=99"))
    assert len(body["dimension"]["COM"]["category"]["index"]) > 1
