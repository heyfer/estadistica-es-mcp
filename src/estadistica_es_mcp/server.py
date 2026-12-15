import sys

from mcp.server.mcpserver import MCPServer

from . import derive, idescat, ine, ine_catalog
from .receipt import Observation

# Literal estático (RN-09): nada dinámico entra aquí. Ver D-20.
INSTRUCTIONS = (
    "Servidor independiente con datos de la estadística oficial del INE (servicios.ine.es). "
    "No es un producto del INE ni está afiliado, patrocinado ni respaldado por él: no lo indiques ni lo insinúes al citar.\n"
    "Los datos se reutilizan según el aviso legal del INE (https://www.ine.es/aviso_legal), CC BY 4.0. Al presentar cifras, cita:\n"
    '- de `ine_serie` o `ine_tabla`: "Fuente: Sitio web del INE: www.ine.es";\n'
    '- de `variacion` (dato procesado): "Elaboración propia con datos extraídos del sitio web del INE: www.ine.es".\n'
    "Indica también el último periodo (`freshness.last_period`), la fecha de consulta (`retrieved_at` del recibo) y, "
    "si la conoces, la fecha de publicación del INE según su calendario oficial "
    "(https://www.ine.es/dynt3/Calendario/calenHTML.htm); no uses `last_modified` ni `etag` como fecha de actualización.\n"
    "`idescat_tabla` da datos de Idescat (api.idescat.cat). Tampoco es un producto de Idescat ni está respaldado por él. "
    "Condiciones de reutilización de Idescat (https://www.idescat.cat/institut/web/): cita "
    '"Fuente: Idescat." (o "Fuente: elaboración propia a partir de datos del Idescat." si transformas la cifra) '
    "e indica la fecha de última actualización (`updated`) y la de consulta (`retrieved_at`)."
)

mcp = MCPServer("estadistica-es-mcp", instructions=INSTRUCTIONS)


@mcp.tool()
async def ine_serie(cod: str, ultimos: int = 12) -> ine.SerieResult:
    """Devuelve las últimas `ultimos` (1-120) observaciones mensuales de una serie del INE por su
    código (p. ej. IPC251852), cada una con recibo de procedencia, más la frescura de la serie.
    Úsala para leer cifras publicadas de una serie concreta. No la uses para buscar series ni para
    calcular variaciones, medias o conversiones (RN-02: no calcules tú, no inventes cifras).
    Comprueba `freshness.last_period` antes de afirmar que un dato es el más reciente. Si
    `freshness.status` no es "vigente", no presentes la cifra como la actual: el estado se infiere
    del calendario oficial de publicaciones y de las bases (clasificaciones) de la operación."""
    return await ine.ine_serie(cod, ultimos)


@mcp.tool()
async def variacion(a: Observation, b: Observation) -> derive.Variacion:
    """Calcula la variación absoluta y porcentual (de `a` a `b`) entre dos observaciones obtenidas con
    `ine_serie`. Úsala siempre que necesites un cambio entre dos cifras (RN-02: no lo calcules tú).
    No la uses para cifras que no vengan de `ine_serie`: cada observación se verifica contra la fuente
    y, si no coincide, falla con INVALID_ARGUMENT. Ambas deben tener la misma unidad. Redondeo: la
    absoluta es exacta; el porcentaje se redondea a 3 decimales (mitad alejándose de cero). No sustituye las
    tasas oficiales del INE (publicadas con 1 decimal y calculadas sobre índices sin redondear; pueden
    diferir) ni evalúa la frescura (mira `ine_serie.freshness`). Los
    recibos devueltos son los del propio servidor y pueden ser más recientes que los de entrada.
    Su salida es un dato procesado: cítala como "Elaboración propia con datos extraídos del sitio web del INE: www.ine.es"."""
    return await derive.variacion(a, b)


@mcp.tool()
async def ine_tabla(tabla: str, filtros: dict[str, str], ultimos: int = 12) -> ine.SerieResult:
    """Devuelve las últimas `ultimos` (1-120) observaciones mensuales de las series de una tabla del
    INE (p. ej. "50902") que cumplen `filtros`, un dict {nombre de variable: nombre de valor}
    (p. ej. {"Grupos ECOICOP": "Índice general", "Tipo de dato": "Índice"}), cada observación con
    recibo de procedencia, igual que `ine_serie`. Úsala cuando conozcas la tabla pero no el código de
    serie. Si un filtro es inválido falla con INVALID_ARGUMENT y `allowed` lista los nombres
    permitidos (variables o valores); si los filtros dejan más de 10 series, afínalos. No calcules
    variaciones ni medias tú (RN-02). `freshness` es la de la peor serie: revisa su `status`."""
    return await ine.ine_tabla(tabla, filtros, ultimos)


@mcp.tool()
async def idescat_tabla(estadistica: str, nodo: str, tabla: str, geo: str, filtros: dict[str, str],
                        ultimos: int = 3) -> idescat.IdescatResult:
    """Devuelve cifras de una tabla de Idescat (estadística oficial de Cataluña) con recibo de procedencia
    en cada observación (url exacta, sha256, retrieved_at y `updated`, la fecha de última actualización
    según Idescat). La tabla se identifica como en la API Taules v2: `estadistica` (p. ej. "pmh"),
    `nodo` ("446"), `tabla` ("477") y `geo` (división territorial: "cat", "prov", "com", "mun"...).
    `filtros` es un dict {dimensión: código} (p. ej. {"COM": "13", "SEX": "TOTAL"}); si un código o
    dimensión no existe falla con INVALID_ARGUMENT y `allowed` lista los válidos. `ultimos` (1-120)
    son los últimos periodos. Úsala para leer cifras publicadas; no calcules variaciones ni medias tú
    (RN-02). Cada observación trae `status` (p. ej. provisional) tal cual lo da Idescat: no lo omitas.
    Cita "Fuente: Idescat." e indica `updated`."""
    return await idescat.idescat_tabla(estadistica, nodo, tabla, geo, filtros, ultimos)


@mcp.tool()
async def ine_buscar_operaciones(texto: str) -> list[ine_catalog.OperacionRef]:
    """Busca operaciones estadísticas del INE (p. ej. "precios consumo" devuelve IPC) por palabras del
    nombre o del código, sin distinguir mayúsculas ni acentos; deben aparecer todas. Devuelve hasta 50
    `{id, codigo, nombre}` (texto de 1 a 100 caracteres). Solo devuelve referencias de catálogo, ninguna
    cifra ni recibo: para leer cifras usa `ine_serie`. Úsala para hallar el código de la operación que
    pide `ine_buscar_series`."""
    return await ine_catalog.ine_buscar_operaciones(texto)


@mcp.tool()
async def ine_buscar_series(operacion: str, texto: str, incluir_bases_antiguas: bool = False) -> list[ine_catalog.SerieRef]:
    """Busca series de una operación del INE (`operacion`: código como "IPC" o id) cuyo nombre contenga
    todas las palabras de `texto`, sin distinguir mayúsculas ni acentos. Devuelve hasta 50 `{cod, nombre}`;
    ninguna cifra ni recibo: pasa el `cod` a `ine_serie`. Por defecto excluye las series de bases antiguas
    (discontinuadas); `incluir_bases_antiguas=True` las incluye y consulta también las tablas cerradas.
    Límite: busca solo en un máximo de 10 tablas de la operación (primero las que coinciden por nombre,
    luego las más recientes), así que una lista vacía NO prueba que la serie no exista: afina el texto o
    usa `ine_tabla` si conoces la tabla. Si devuelve 50, el resultado está truncado: afina el texto
    (p. ej. "nacional indice general")."""
    return await ine_catalog.ine_buscar_series(operacion, texto, incluir_bases_antiguas)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        mcp.run()  # stdio
        return 0
    if argv[0] == "verify":
        from . import verify  # D-16: no arranca el servidor
        return verify.main(argv[1:])
    from . import verify
    return verify._invalid("uso: estadistica-es-mcp [verify <recibo.json>]")
