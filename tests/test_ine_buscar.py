import json
from datetime import date

import httpx
import pytest
from conftest import BASE, CLASIF_URL
from mcp.client import Client

from estadistica_es_mcp.server import mcp

CACHE = "https://servicios.ine.es/wstempus/jsCache/ES"
OPS_URL = f"{BASE}/OPERACIONES_DISPONIBLES"
TABLAS_URL = f"{BASE}/TABLAS_OPERACION/IPC"
PEQUENAS = [24077, 24078, 24079, 24080, 24081, 35083, 76134, 53458, 53459]  # las tablas con fixture


def tabla_url(i):
    return f"{CACHE}/SERIES_TABLA/{i}"


async def call(tool, **args):
    async with Client(mcp) as client:
        return await client.call_tool(tool, args)


def err(r, tool):
    assert r.is_error
    prefix = f"Error executing tool {tool}: "
    assert r.content[0].text.startswith(prefix)
    return json.loads(r.content[0].text[len(prefix):])


def items(r):
    assert not r.is_error, r.content
    return r.structured_content["result"]


def subset(net, ids=PEQUENAS):
    """D-13/D-10: lista real reducida a un subconjunto de sus elementos (sin grabar tablas de MB)."""
    net.mutate(TABLAS_URL, lambda b: [t for t in b if t["Id"] in ids])


async def series(net=None, **kw):
    if net is not None:
        subset(net)
    return items(await call("ine_buscar_series", operacion="IPC", **kw))


# ---------- ine_buscar_operaciones

async def test_precios_consumo_devuelve_ipc():
    r = items(await call("ine_buscar_operaciones", texto="precios consumo"))
    assert "IPC" in [o["codigo"] for o in r]
    ipc = next(o for o in r if o["codigo"] == "IPC")
    assert ipc["id"] == 25 and "Precios de Consumo" in ipc["nombre"]


@pytest.mark.parametrize("texto", ["PRECIOS  de CONSUMO", "índice precios consumo", "Índice de PRECIÓS consumo"])
async def test_operaciones_ignora_acentos_y_mayusculas(texto):
    assert "IPC" in [o["codigo"] for o in items(await call("ine_buscar_operaciones", texto=texto))]


async def test_operaciones_busca_tambien_en_el_codigo():
    assert [o["id"] for o in items(await call("ine_buscar_operaciones", texto="ipca"))] == [18]


async def test_operaciones_sin_coincidencias_es_lista_vacia():
    assert items(await call("ine_buscar_operaciones", texto="zzzqqq")) == []


@pytest.mark.parametrize("texto", ["", "   ", "¿¡?!", "a" * 101])
async def test_operaciones_texto_invalido_sin_peticiones(net, texto):
    assert err(await call("ine_buscar_operaciones", texto=texto), "ine_buscar_operaciones")["code"] == "INVALID_ARGUMENT"
    assert net.calls == []


async def test_operaciones_tope_50(net):
    big = [{"Id": i + 1, "Nombre": f"Estadística {i}", "Codigo": f"E{i}"} for i in range(80)]
    net.mutate(OPS_URL, lambda b: big)
    assert len(items(await call("ine_buscar_operaciones", texto="estadistica"))) == 50


def with_item(i, **kw):
    """Mutación D-10: cambia campos del elemento i de una lista real (o la reemplaza si kw está vacío)."""
    def fn(body):
        body[i] = {**body[i], **kw}
        return body
    return fn


@pytest.mark.parametrize("fn", [
    lambda b: [1, 2], lambda b: {"a": 1}, lambda b: [],
    with_item(0, Id="x"), with_item(0, Id=True), with_item(-1, Nombre=None), with_item(-1, Codigo=7),
])
async def test_operaciones_malformada_es_upstream(net, fn):
    net.mutate(OPS_URL, fn)
    r = await call("ine_buscar_operaciones", texto="precios consumo")
    assert err(r, "ine_buscar_operaciones")["code"] == "UPSTREAM"


# ---------- ine_buscar_series

async def test_general_por_defecto_incluye_serie_vigente(net):
    r = await series(net, texto="general")
    assert "IPC290751" in [s["cod"] for s in r]
    assert next(s for s in r if s["cod"] == "IPC290751")["nombre"] == "Nacional. Índice general. Índice."


@pytest.mark.parametrize("texto, cod", [("alimentos bebidas", "IPC251859"), ("covid", "IPC251719")])
async def test_bases_antiguas_excluidas_por_defecto_y_incluidas_a_peticion(net, texto, cod):
    # 24080 = Base 2021 (clasificación 90); 35083 = Base 2016 (49); la vigente es Base 2025 (120), de 2026-01-30
    assert cod not in {s["cod"] for s in await series(net, texto=texto)}
    assert cod in {s["cod"] for s in await series(net, texto=texto, incluir_bases_antiguas=True)}


async def test_general_excluye_base_1992_por_defecto(net):
    # acceptance tal cual: ninguna serie grabada es Base 1992 (Id 7), así que se muta FK_Clasificacion (D-10)
    subset(net, [24081])  # sola: sus COD también salen con base 120 en 24077/24078
    net.mutate(tabla_url(24081), lambda b: [{**s, "FK_Clasificacion": 7} for s in b])
    assert await series(texto="general") == []
    assert len(await series(texto="general", incluir_bases_antiguas=True)) > 0


async def test_base_aun_no_antigua_si_la_nueva_no_ha_empezado(net, clock):
    clock(date(2026, 1, 29))  # D-12: la Base 2025 empieza el 2026-01-30 (Madrid), todavía no manda
    assert "IPC251859" in {s["cod"] for s in await series(net, texto="alimentos bebidas")}


async def test_tablas_cerradas_solo_con_incluir_bases_antiguas(net):
    await series(net, texto="alimentos")
    assert tabla_url(53458) not in net.calls
    http_reset_and_subset(net)
    r = await series(net, texto="alimentos", incluir_bases_antiguas=True)
    assert tabla_url(53458) in net.calls and "IPC290811" in [s["cod"] for s in r]


def http_reset_and_subset(net):
    from estadistica_es_mcp import http
    http.reset()
    net.calls.clear()


async def test_orden_de_tablas_primero_las_que_coinciden_por_nombre(net):
    await series(net, texto="provincias")
    pedidas = [u for u in net.calls if "SERIES_TABLA" in u]
    assert pedidas[0] == tabla_url(24081)  # "Índice general por provincias"


async def test_tope_50_y_sin_duplicados(net):
    r = await series(net, texto="indice general")
    cods = [s["cod"] for s in r]
    assert len(cods) == 50 == len(set(cods))


async def test_presupuesto_en_frio_y_cache(net):
    await series(net, texto="general", incluir_bases_antiguas=True)
    assert len(net.calls) <= 13 and len(net.calls) == len(set(net.calls))
    antes = len(net.calls)
    await series(texto="general", incluir_bases_antiguas=True)
    assert len(net.calls) == antes


async def test_tope_de_10_tablas_sobre_el_listado_completo(net):
    sin_fixture = {t["Id"] for t in net.load(TABLAS_URL)["body"]} - set(PEQUENAS)
    for i in sin_fixture:  # cuerpo grabado de otra tabla; no se afirma su contenido (D-10, D-13)
        net.overrides[tabla_url(i)] = net.load(tabla_url(24077))
    await series(texto="general")
    pedidas = [u for u in net.calls if "SERIES_TABLA" in u]
    assert len(pedidas) == 10 and len(net.calls) == 13
    assert pedidas[0] == tabla_url(25333)  # coincide por nombre, la más reciente (27 nov), Id menor


@pytest.mark.parametrize("op", ["", "a" * 21, "IPC/../x", "IPC 1", "ÍPC", "IPC?x=1"])
async def test_operacion_invalida_sin_peticiones(net, op):
    r = await call("ine_buscar_series", operacion=op, texto="general")
    assert err(r, "ine_buscar_series")["code"] == "INVALID_ARGUMENT" and net.calls == []


@pytest.mark.parametrize("texto", ["", "!!!", "a" * 101])
async def test_series_texto_invalido_sin_peticiones(net, texto):
    r = await call("ine_buscar_series", operacion="IPC", texto=texto)
    assert err(r, "ine_buscar_series")["code"] == "INVALID_ARGUMENT" and net.calls == []


async def test_operacion_desconocida_not_found_con_una_sola_peticion(net):
    r = await call("ine_buscar_series", operacion="ZZZ", texto="general")
    assert err(r, "ine_buscar_series")["code"] == "NOT_FOUND" and net.calls == [OPS_URL]


@pytest.mark.parametrize("op", ["ipc", "25"])
async def test_operacion_por_codigo_sin_mayusculas_o_por_id(net, op):
    subset(net)
    assert "IPC290751" in [s["cod"] for s in items(await call("ine_buscar_series", operacion=op, texto="general"))]
    assert TABLAS_URL in net.calls and CLASIF_URL in net.calls


async def test_resultado_vacio_es_lista_vacia(net):
    assert await series(net, texto="zzzqqq") == []


# ---------- ine_buscar_series: respuestas mal formadas => UPSTREAM, sin construir URLs con ellas

async def upstream(net, url, fn, **kw):
    subset(net)
    net.mutate(url, fn)
    r = await call("ine_buscar_series", operacion=kw.get("operacion", "IPC"), texto="alimentos")
    assert err(r, "ine_buscar_series")["code"] == "UPSTREAM"
    assert all(u.startswith("https://servicios.ine.es/wstempus/") and ".." not in u and "x" not in u.rsplit("/", 1)[1]
               for u in net.calls)


IPC_I = 12  # posición de IPC (Id 25) en OPERACIONES_DISPONIBLES


@pytest.mark.parametrize("fn", [lambda b: [1, 2], with_item(IPC_I, Codigo="IPC/../x"), with_item(IPC_I, Id="../x"),
                                with_item(IPC_I, Id=0), with_item(IPC_I, Id=True)])
async def test_operaciones_malformada_en_series(net, fn):
    await upstream(net, OPS_URL, fn, operacion="25")


def tabla_mut(**kw):
    def fn(b):
        sel = [t for t in b if t["Id"] in PEQUENAS]
        sel[0] = {**sel[0], **kw}
        return sel
    return fn


@pytest.mark.parametrize("kw", [{"Id": "../x"}, {"Id": None}, {"Id": True}, {"Id": 0}, {"Nombre": None},
                                {"Ultima_Modificacion": "ayer"}, {"Ultima_Modificacion": None}])
async def test_tablas_malformada(net, kw):
    await upstream(net, TABLAS_URL, tabla_mut(**kw))


@pytest.mark.parametrize("fn", [lambda b: {}, lambda b: 0])
async def test_tablas_cuerpo_falsy_no_es_lista_vacia(net, fn):
    await upstream(net, TABLAS_URL, fn)


@pytest.mark.parametrize("fn", [lambda b: {"a": 1}, lambda b: [], lambda b: [1], with_item(0, Id="x"),
                                with_item(0, Nombre=3), with_item(0, Fecha="x")])
async def test_clasificaciones_malformada(net, fn):
    await upstream(net, CLASIF_URL, fn)


@pytest.mark.parametrize("fn", [with_item(0, COD=5), with_item(0, COD="IPC/../x"), with_item(-1, Nombre=None),
                                with_item(-1, FK_Clasificacion="x"), with_item(-1, FK_Clasificacion=True),
                                lambda b: [1], lambda b: {"a": 1}])
async def test_series_tabla_malformada(net, fn):
    await upstream(net, tabla_url(24080), fn)  # en la lista: la serie mala siempre se valida, coincida o no


async def test_tabla_inexistente_o_caida_es_upstream(net):
    subset(net)
    net.overrides[tabla_url(24080)] = httpx.Response(404)
    r = await call("ine_buscar_series", operacion="IPC", texto="alimentos")
    assert err(r, "ine_buscar_series")["code"] == "UPSTREAM"
