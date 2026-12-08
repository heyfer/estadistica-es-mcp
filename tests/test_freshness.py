"""Frescura de ine_serie (D-12): calendario oficial + bases, reloj simulado."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from conftest import CAL_URL, CLASIF_URL, DATOS_NEW_URL, SERIE_NEW_URL, SERIE_URL
from test_ine_serie import call, err

MAD = ZoneInfo("Europe/Madrid")


def madrid(ms: int) -> date:
    return datetime.fromtimestamp(ms / 1000, MAD).date()


def pub_date(net, anyo, periodo) -> date:
    """Fecha Madrid de la publicación completa (no Avance) del periodo, del calendario grabado."""
    (d,) = [madrid(e["Fecha"]) for e in net.load(CAL_URL)["body"]
            if (e["Anyo"], e["FK_Periodo"]) == (anyo, periodo) and not e["Nombre"].split(". ")[1].startswith("Avance")]
    return d


async def fresh(cod):
    r = await call(cod=cod, ultimos=2)
    assert not r.is_error, r.content
    return r.structured_content["freshness"]


async def test_old_base_is_discontinuada(clock):
    clock(date(2026, 12, 1))
    f = await fresh("IPC251852")
    assert f["status"] == "discontinuada" and f["successor_hint"] is None


async def test_old_base_before_new_base_is_not_discontinuada(net, clock):
    # Base 2025 arranca 2026-01-30; el día 2026-01-15 aún no existe. Dic-2025 se publica ese día (estricto <)
    assert pub_date(net, 2025, 12) == date(2026, 1, 15)
    clock(date(2026, 1, 16))
    assert (await fresh("IPC251852"))["status"] == "vigente"


async def test_new_base_previous_month_is_vigente(net, clock):
    clock(pub_date(net, 2026, 10).replace(day=20))
    f = await fresh("IPC290751")
    assert f["last_period"] == "2026-10" and f["status"] == "vigente"


async def test_publication_day_itself_is_still_vigente_next_day_is_not(net, clock):
    nov = pub_date(net, 2026, 11)
    clock(nov)  # el día de publicación la cifra puede no estar: no se exige
    assert (await fresh("IPC290751"))["status"] == "vigente"
    clock(nov + timedelta(days=1))
    assert (await fresh("IPC290751"))["status"] == "desactualizada"


@pytest.mark.parametrize("url,fn", [
    (SERIE_URL, lambda b: b.update(FK_Operacion="25?x=")),
    (SERIE_URL, lambda b: b.update(FK_Operacion=None)),
    (SERIE_URL, lambda b: b.update(FK_Operacion=True)),
    (SERIE_URL, lambda b: b.update(FK_Operacion=0)),
    (SERIE_URL, lambda b: b.update(FK_Publicacion="8?x=")),
    (SERIE_URL, lambda b: b.update(FK_Publicacion=None)),
    (SERIE_URL, lambda b: b.update(FK_Publicacion=[8])),
    (SERIE_URL, lambda b: b.update(FK_Clasificacion="90")),
    (CLASIF_URL, lambda b: []),
    (CLASIF_URL, lambda b: [1]),
    (CLASIF_URL, lambda b: {"a": 1}),
    (CLASIF_URL, lambda b: b[0].update(Nombre=None)),
    (CLASIF_URL, lambda b: b[0].update(Fecha="x")),
    (CLASIF_URL, lambda b: b[0].update(Id=None)),
    (CAL_URL, lambda b: []),
    (CAL_URL, lambda b: [1]),
    (CAL_URL, lambda b: b[0].update(Anyo="2026")),
    (CAL_URL, lambda b: b[0].update(FK_Periodo=None)),
    (CAL_URL, lambda b: b[0].update(Fecha=None)),
    (CAL_URL, lambda b: next(e for e in b if ". Avance" in e["Nombre"]).update(Fecha=None)),
    (CAL_URL, lambda b: b[0].update(Nombre=7)),
])
async def test_malformed_freshness_inputs_are_upstream(net, url, fn):
    net.mutate(url, fn)
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"


@pytest.mark.parametrize("field,value", [
    ("FK_Operacion", "25?x="), ("FK_Operacion", None), ("FK_Publicacion", "8?x="), ("FK_Publicacion", None)])
async def test_bad_ids_make_no_request_to_derived_url(net, field, value):
    net.mutate(SERIE_URL, lambda b: b.update({field: value}))
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"
    assert all("CLASIFICACIONES" not in u and "PUBLICACIONFECHA" not in u for u in net.calls)


@pytest.mark.parametrize("url", [CLASIF_URL, CAL_URL])
async def test_5xx_on_freshness_sources_is_upstream(net, url):
    net.overrides[url] = httpx.Response(503, text="x")
    assert err(await call(cod="IPC251852", ultimos=2))["code"] == "UPSTREAM"


async def test_non_base_or_missing_classification_is_never_discontinuada(net):
    for fn in (lambda b: b.update(FK_Clasificacion=None), lambda b: b.pop("FK_Clasificacion"),
               lambda b: b.update(FK_Clasificacion=999999)):
        net.mutate(SERIE_URL, fn)
        assert (await fresh("IPC251852"))["status"] != "discontinuada"


async def test_classification_order_is_by_fecha_not_position(net, clock):
    net.mutate(CLASIF_URL, lambda b: b.reverse())
    assert (await fresh("IPC251852"))["status"] == "discontinuada"
