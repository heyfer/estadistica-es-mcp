# estadistica-es-mcp

Servidor [MCP](https://modelcontextprotocol.io) que da a un agente acceso a la estadística oficial española del INE (Instituto Nacional de Estadística) **con un recibo de procedencia en cada cifra**.

> Proyecto no oficial; no está afiliado, patrocinado ni respaldado por el INE.

## Qué es y por qué recibos

Un LLM que cita una cifra económica puede equivocarse o inventarla. Aquí el LLM **no calcula ni inventa cifras** (RN-02): las lee y las deriva con herramientas deterministas, y cada observación lleva un **recibo** (`receipt`) con:

- `url`: la URL exacta del INE que se consultó, reproducible;
- `retrieved_at`: instante UTC de la consulta;
- `sha256`: hash canónico (RFC 8785) de las observaciones;
- `etag` y `last_modified`: cabeceras HTTP que devolvió el servidor del INE (informativas; ver "Cómo citar");
- `data_type` en cada observación: provisional/definitivo tal cual lo da la fuente, sin reinterpretar.

Cualquiera puede comprobar un recibo sin arrancar el servidor: `uv run estadistica-es-mcp verify recibo.json` (la salida JSON de `ine_serie`) vuelve a pedir la serie al INE y compara el hash.

## Instalación y arranque

Requisitos: Python 3.12+ y [uv](https://docs.astral.sh/uv/). El repositorio es privado y el paquete **no está publicado en PyPI** ni en el registro MCP: se usa desde un clon local.

```bash
git clone <url-del-repo> estadistica-es-mcp && cd estadistica-es-mcp
uv sync
uv run estadistica-es-mcp            # servidor MCP por stdio
```

Solo hay transporte **stdio** (D-01; HTTP queda para una tarea futura).

**Claude Code**

```bash
claude mcp add estadistica-es-mcp -- uv --directory /ruta/absoluta/al/repo run estadistica-es-mcp
```

**Claude Desktop** (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "estadistica-es-mcp": {
      "command": "uv",
      "args": ["--directory", "/ruta/absoluta/al/repo", "run", "estadistica-es-mcp"]
    }
  }
}
```

**MCP Inspector** (prueba manual)

```bash
npx @modelcontextprotocol/inspector uv run estadistica-es-mcp
```

## Herramientas

| Herramienta | Para qué | ¿Devuelve recibos? |
|---|---|---|
| `ine_buscar_operaciones(texto)` | Encontrar el código de una operación (p. ej. "precios consumo" da `IPC`) | No: solo referencias de catálogo |
| `ine_buscar_series(operacion, texto, incluir_bases_antiguas=False)` | Encontrar series de una operación por palabras de su nombre | No: solo `{cod, nombre}` |
| `ine_serie(cod, ultimos=12)` | Últimas observaciones mensuales de una serie, más su frescura | Sí, en cada observación |
| `ine_tabla(tabla, filtros, ultimos=12)` | Lo mismo para las series de una tabla que cumplan unos filtros | Sí, en cada observación |
| `idescat_tabla(estadistica, nodo, tabla, geo, filtros, ultimos=3)` | Cifras de una tabla de Idescat (Cataluña), p. ej. `("pmh", "446", "477", "com", {"COM": "13", "SEX": "TOTAL"})` = población del Barcelonès | Sí, en cada observación, con `updated` de Idescat |
| `variacion(a, b)` | Variación absoluta y porcentual entre dos observaciones de `ine_serie` | Sí: devuelve los recibos de las dos entradas, verificados contra la fuente |

Cada respuesta con cifras incluye `freshness`: último periodo y `status` (`vigente` o `discontinuada`).

### Recibos de Idescat (experimental)

`idescat_tabla` lee la [API Taules v2](https://www.idescat.cat/dev/api/taules/) (JSON-stat 2.0) y pone en cada observación un recibo con `source: "Idescat"`, la `url` exacta, `retrieved_at`, `sha256` (RFC 8785 sobre `series`, `period`, `value`, `unit`, `status`) y `updated`, la fecha de última actualización que declara Idescat. `series` identifica la celda con sus dimensiones no temporales (`COM=13;SEX=TOTAL;CONCEPT=POP`) y `status` lleva el estado JSON-stat tal cual (p. ej. provisional).

La API de Idescat **ignora en silencio** los códigos de filtro que no existen y devuelve la tabla sin filtrar (comprobado el 2026-12-11: `COM=99` da 200 con las 44 comarcas). El servidor comprueba cada filtro contra la respuesta y, si no se aplicó, falla con `INVALID_ARGUMENT` y la lista de códigos válidos en `allowed`.

`verify` reconoce el origen del recibo: para Idescat vuelve a pedir la misma URL y, además de `MATCH`/`REVISED`/`GONE`, devuelve `receipt_updated` y `updated` para ver si Idescat actualizó la tabla entre medias.

## Ejemplo de recibo real

Captura del 2026-12-08 (2026-12-08T19:55:00.483962+00:00 UTC) de `ine_serie("IPC290751", ultimos=3)`, el índice general nacional del IPC, **sin editar** (`unit` y `data_type` son los códigos del INE tal cual, sin traducir):

```json
{
  "observations": [
    {
      "series": "IPC290751",
      "label": "Nacional. Índice general. Índice.",
      "period": "2026-08",
      "value": 104.638,
      "unit": "133",
      "data_type": "1",
      "receipt": {
        "source": "INE",
        "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751?nult=3",
        "retrieved_at": "2026-12-08T19:55:09.427807Z",
        "sha256": "578896409a87aaaab038843609a57a5e1ed610d15cc57ebfb54fe0296ce51176",
        "etag": "\"1796759709:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
        "last_modified": "Tue, 08 Dec 2026 19:55:07 GMT"
      }
    },
    {
      "series": "IPC290751",
      "label": "Nacional. Índice general. Índice.",
      "period": "2026-09",
      "value": 104.978,
      "unit": "133",
      "data_type": "1",
      "receipt": {
        "source": "INE",
        "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751?nult=3",
        "retrieved_at": "2026-12-08T19:55:09.427807Z",
        "sha256": "578896409a87aaaab038843609a57a5e1ed610d15cc57ebfb54fe0296ce51176",
        "etag": "\"1796759709:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
        "last_modified": "Tue, 08 Dec 2026 19:55:07 GMT"
      }
    },
    {
      "series": "IPC290751",
      "label": "Nacional. Índice general. Índice.",
      "period": "2026-10",
      "value": 105.651,
      "unit": "133",
      "data_type": "1",
      "receipt": {
        "source": "INE",
        "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751?nult=3",
        "retrieved_at": "2026-12-08T19:55:09.427807Z",
        "sha256": "578896409a87aaaab038843609a57a5e1ed610d15cc57ebfb54fe0296ce51176",
        "etag": "\"1796759709:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
        "last_modified": "Tue, 08 Dec 2026 19:55:07 GMT"
      }
    }
  ],
  "freshness": {
    "last_period": "2026-10",
    "periodicity": "M",
    "status": "vigente",
    "successor_hint": null
  }
}
```

Para verificarlo, guarda el JSON anterior como `recibo.json` y ejecuta:

```bash
uv run estadistica-es-mcp verify recibo.json
```

Salida real de esa verificación (2026-12-08):

```json
{"result": "MATCH", "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751?nult=3", "receipt_retrieved_at": "2026-12-08T19:55:09.427807+00:00", "retrieved_at": "2026-12-08T19:55:46.466402+00:00", "changed": [], "missing": []}
```

Códigos de salida de `verify`:

| Código | Resultado | Significado |
|---|---|---|
| 0 | `MATCH` | El INE sigue devolviendo exactamente esas cifras |
| 1 | `REVISED` | Algún periodo ha cambiado (`changed` lo detalla): el INE revisó el dato |
| 2 | `GONE` | La serie ya no existe o algún periodo del recibo ya no aparece |
| 3 | `INVALID` | Fichero ilegible, manipulado (hash distinto) o URL no confiable; no hace peticiones |
| 4 | `ERROR` | Fallo transitorio o de la fuente al volver a pedir |

Aviso (D-16): `GONE` también puede ocurrir con un recibo legítimo si la consulta original usaba `ultimos` y el periodo ya salió de esa ventana, o si el INE retira la serie; `REVISED` es normal con datos provisionales. Un `MATCH` hoy no garantiza `MATCH` mañana. Una demostración completa está en [docs/demo.md](docs/demo.md).

## Notario de cifras: verificar respuestas de los MCP oficiales

`verify` también comprueba respuestas de los servidores MCP oficiales, sin arrancar ninguno de ellos. Guarda en un fichero la salida JSON de la herramienta (o el `CallToolResult` completo, con `structuredContent` o un único texto JSON) y ejecuta `uv run estadistica-es-mcp verify respuesta.json`.

| Fuente | Herramienta | De dónde sale la URL | Qué compara |
|---|---|---|---|
| [MCP del INE](https://github.com/es-ine/mcp) | `ine_select_multiple_table_data` | `receipt.api_url` si la respuesta trae recibo; si no, se reconstruye desde `table_id`, `applied_filters` y `applied_period` con `det=2&tip=A` (`url_reconstructed: true`) | `Valor`, `Secreto` y tipo de dato de cada serie y fecha. Si hay recibo, antes comprueba que `results` coincide con su `sha256` (RFC 8785); si no, `INVALID` |
| [MCP de Idescat](https://github.com/idescat/mcp) | `get_table_data` | `href` del dataset JSON-stat (API de tablas v2) | `value` y `status` de cada celda; informa de `updated` antes y ahora |

La salida es `{"result", "source", "items": [...]}`, con un elemento por tabla y los mismos códigos de salida de arriba; el resultado global es el peor de los elementos (`INVALID` > `ERROR` > `GONE` > `REVISED` > `MATCH`). Las peticiones bloqueadas (con `error`) se ignoran.

Seguridad: el fichero es no confiable. Solo se piden URLs `https` de `servicios.ine.es` (`DATOS_TABLA`) y `api.idescat.cat` (`/taules/v2/.../data`) que encajan con un patrón estricto; el servidor MCP también usa `api.idescat.cat` para `idescat_tabla`.

Límites: sin recibo, una respuesta del INE no se puede comprobar contra manipulación (solo contra la fuente), y la URL reconstruida asume los valores por defecto del servidor oficial. Idescat no devuelve fecha de consulta, así que `receipt_retrieved_at` es `null`. Los tests de Idescat usan una respuesta real grabada (pmh/446/477) y, para casos de forma poco comunes, un dataset sintético. Con `_LAST_`, cuando Idescat publica un año nuevo el más antiguo sale de la ventana y `verify` da `GONE`, igual que con `ultimos` en el INE.

## Resultados del golden set

El runner determinista (`uv run python -m evals.run`, sin LLM) ejecuta 22 casos contra el servidor en proceso y compara con valores de publicaciones oficiales del INE. Última ejecución confirmada (2026-12-08, exit 0): **22/22 pasados**: 12 casos de valor y 2 derivados con el valor exacto y su recibo, 4 de obsolescencia y 4 de rechazo (error tipado). Los casos, cada uno con la URL de su publicación oficial, están en [evals/golden.yaml](evals/golden.yaml).

Los casos los confirma un humano contra la publicación oficial (D-19); los agentes nunca marcan `confirmado: true`. Excepción reconocida al principio 8: en los casos *derivado* el oráculo da la tasa oficial y el servidor calcula otra cosa (ver "Límites"), así que se comprueba la aritmética, no que coincida con la publicación. Los ficheros de cada ejecución (`evals/runs/*.json`) están en `.gitignore`.

## Límites

- Solo series **mensuales** y de escala 1; `ultimos` entre 1 y 120.
- `ine_tabla` admite filtros que dejen como máximo 10 series.
- Las búsquedas devuelven como máximo 50 resultados y `ine_buscar_series` mira como máximo 10 tablas: **una lista vacía no prueba que la serie no exista**.
- `variacion` **no es una tasa oficial** (D-15): redondea a 3 decimales sobre los índices publicados; el INE calcula sus tasas sobre índices internos y las publica con 1 decimal. Ejemplo: índice IPC251852 de 2025-11 a 2025-12: `variacion` da 0,343; la tasa oficial (serie IPC251855) es 0,3.
- `verify` puede dar `GONE`/`REVISED` por la ventana de `ultimos` o por revisiones (arriba).
- Caché en memoria de 1 hora por URL (D-11).
- Solo stdio. Depende de la disponibilidad de `servicios.ine.es` y `api.idescat.cat`, los únicos hosts permitidos.
- `idescat_tabla`: un código por dimensión, hasta 200 cifras por llamada, los valores nulos (dato no disponible) se omiten y no hay frescura ni buscador de tablas (el MCP oficial de Idescat, `https://api.idescat.cat/mcp`, ya sirve para encontrarlas). `verify` aún no consulta la API de Rectificaciones de Idescat.
- No hay aún modo de evaluación con LLM (D-19).
- El servidor declara en sus `instructions` las dos cadenas de cita y el enlace al aviso legal, y la descripción de `variacion` indica la cita de dato procesado. Las salidas JSON no llevan la cita: la añade el agente (D-20).
- Publicar en PyPI o en el registro MCP está pendiente y requiere confirmación explícita del usuario (principio 14).

## Datos y aviso legal

Los datos proceden de la API Tempus del INE (`servicios.ine.es`). Según su [aviso legal](https://www.ine.es/aviso_legal) (detalle en [las condiciones de reutilización](https://www.ine.es/dyngs/AYU/index.htm?cid=125)), salvo indicación contraria:

- La información se reutiliza bajo **CC BY 4.0**, solo la información cuya fuente original es el INE.
- Cita: **"Fuente: Sitio web del INE: www.ine.es"** para datos sin procesar, o **"Elaboración propia con datos extraídos del sitio web del INE: www.ine.es"** si los has procesado (p. ej. con `variacion`).
- Menciona la fecha de la última actualización.
- No indiques, insinúes ni sugieras que el INE participa, patrocina o respalda la reutilización.
- La reutilización es bajo tu propia cuenta y riesgo; el incumplimiento de las condiciones puede sancionarse (art. 11, Ley 37/2007).

**Cómo citar la fecha.** Las cabeceras `last_modified`/`etag` del recibo no reflejan cuándo cambió el contenido, así que no las uses como fecha de actualización. Cita (a) el último periodo de la serie (`freshness.last_period`) y la fecha de consulta (`retrieved_at` del recibo), y (b), si la conoces, la fecha de publicación del INE según su [calendario oficial](https://www.ine.es/dynt3/Calendario/calenHTML.htm).

Este proyecto es independiente: no es un producto del INE, no está afiliado, patrocinado ni respaldado por él.

Los datos de Idescat siguen sus [condiciones de reutilización](https://www.idescat.cat/institut/web/): cita **"Fuente: Idescat."** (o **"Fuente: elaboración propia a partir de datos del Idescat."** si los transformas), indica la fecha de última actualización (`updated`), no alteres su sentido ni sugieras que Idescat respalda el uso. Este proyecto tampoco está afiliado a Idescat.

## Licencia

El **código** es MIT ([LICENSE](LICENSE)). Los **datos** del INE siguen sus propias condiciones (CC BY 4.0, arriba); son licencias distintas e independientes.

## Desarrollo

```bash
uv sync
uv run pytest                 # offline, con fixtures grabadas
uv run pytest -m live         # contra la API real (red)
uv run python -m evals.run    # golden set
```
