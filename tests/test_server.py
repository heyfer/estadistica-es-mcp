from mcp.client import Client

from estadistica_es_mcp.server import mcp


async def test_lists_ine_serie_and_not_ping():
    async with Client(mcp) as client:
        names = [t.name for t in (await client.list_tools()).tools]
        assert "ine_serie" in names and "ping" not in names


async def test_instructions_cite_ine_and_disclaim_endorsement():
    async with Client(mcp) as client:
        ins = client.instructions
    assert ins is not None
    for s in (
        "https://www.ine.es/aviso_legal",
        "CC BY 4.0",
        '"Fuente: Sitio web del INE: www.ine.es"',
        '"Elaboración propia con datos extraídos del sitio web del INE: www.ine.es"',
        "ni está afiliado, patrocinado ni respaldado",
        "https://www.ine.es/dynt3/Calendario/calenHTML.htm",
    ):
        assert s in ins


async def test_variacion_description_says_processed_citation():
    cita = "Elaboración propia con datos extraídos del sitio web del INE: www.ine.es"
    async with Client(mcp) as client:
        d = {t.name: (t.description or "") for t in (await client.list_tools()).tools}
    assert cita in d["variacion"]
    assert cita not in d["ine_serie"] and cita not in d["ine_tabla"]


async def test_instructions_cite_idescat_and_disclaim_endorsement():
    async with Client(mcp) as client:
        ins = client.instructions
    for s in ('"Fuente: Idescat."', '"Fuente: elaboración propia a partir de datos del Idescat."',
              "https://www.idescat.cat/institut/web/", "Tampoco es un producto de Idescat", "`updated`"):
        assert s in ins
