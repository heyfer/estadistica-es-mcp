# Demo: "¿Cuál es el último IPC?"

Capturas **reales** del 2026-12-08 (2026-12-08T19:55:00.483962+00:00 UTC), obtenidas llamando a las herramientas del servidor en proceso (cliente MCP en memoria). Salidas sin editar; solo se acortan listas con "… N elementos omitidos". Si repites la demo, las fechas de recibo y las cabeceras `etag`/`last_modified` cambiarán, y los valores solo si el INE publica o revisa datos.

## 1. Encontrar la operación

`ine_buscar_operaciones("precios consumo")`

```json
{
  "result": [
    {
      "id": 18,
      "codigo": "IPCA",
      "nombre": "Índice de Precios de Consumo Armonizado (IPCA)"
    },
    {
      "id": 25,
      "codigo": "IPC",
      "nombre": "Índice de Precios de Consumo (IPC)"
    }
  ]
}
```

## 2. Encontrar la serie

`ine_buscar_series("IPC", "nacional indice general")` devolvió 18 series; se muestran las 4 primeras:

```json
{
  "result": [
    {
      "cod": "IPC290750",
      "nombre": "Nacional. Índice general. Variación anual."
    },
    {
      "cod": "IPC290751",
      "nombre": "Nacional. Índice general. Índice."
    },
    {
      "cod": "IPC290752",
      "nombre": "Nacional. Índice general. Variación mensual."
    },
    {
      "cod": "IPC290753",
      "nombre": "Nacional. Índice general. Variación en lo que va de año."
    },
    "… 14 elementos omitidos"
  ]
}
```

`IPC290751` es el índice general nacional.

## 3. Leer la serie vigente, con recibo

`ine_serie("IPC290751", ultimos=3)`. Último periodo **2026-10**, `status: "vigente"`:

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

## 4. Frescura: una serie discontinuada

`ine_serie("IPC251852", ultimos=3)`: la misma serie en una base antigua. Su `freshness.status` es `discontinuada`, el último periodo es 2025-12 y `successor_hint` es `null` (el servidor no inventa sucesora):

```json
{
  "observations": [
    {
      "series": "IPC251852",
      "label": "Nacional. Índice general. Índice.",
      "period": "2025-10",
      "value": 119.301,
      "unit": "133",
      "data_type": "1",
      "receipt": {
        "source": "INE",
        "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC251852?nult=3",
        "retrieved_at": "2026-12-08T19:55:10.469250Z",
        "sha256": "5bf9ef560c342ccc688a17c64eedd4b84049d1a768a3254729260bc254ba0338",
        "etag": "\"1796759710:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
        "last_modified": "Tue, 08 Dec 2026 19:55:08 GMT"
      }
    },
    {
      "series": "IPC251852",
      "label": "Nacional. Índice general. Índice.",
      "period": "2025-11",
      "value": 119.532,
      "unit": "133",
      "data_type": "1",
      "receipt": {
        "source": "INE",
        "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC251852?nult=3",
        "retrieved_at": "2026-12-08T19:55:10.469250Z",
        "sha256": "5bf9ef560c342ccc688a17c64eedd4b84049d1a768a3254729260bc254ba0338",
        "etag": "\"1796759710:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
        "last_modified": "Tue, 08 Dec 2026 19:55:08 GMT"
      }
    },
    {
      "series": "IPC251852",
      "label": "Nacional. Índice general. Índice.",
      "period": "2025-12",
      "value": 119.942,
      "unit": "133",
      "data_type": "1",
      "receipt": {
        "source": "INE",
        "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC251852?nult=3",
        "retrieved_at": "2026-12-08T19:55:10.469250Z",
        "sha256": "5bf9ef560c342ccc688a17c64eedd4b84049d1a768a3254729260bc254ba0338",
        "etag": "\"1796759710:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
        "last_modified": "Tue, 08 Dec 2026 19:55:08 GMT"
      }
    }
  ],
  "freshness": {
    "last_period": "2025-12",
    "periodicity": "M",
    "status": "discontinuada",
    "successor_hint": null
  }
}
```

Un agente no debe presentar esta cifra como la actual.

## 5. Variación, calculada por herramienta

`variacion(a=2026-09, b=2026-10)` con las observaciones del paso 3:

```json
{
  "absoluta": 0.673,
  "porcentual": 0.641,
  "unit": "133",
  "data_types": [
    "1",
    "1"
  ],
  "receipts": [
    {
      "source": "INE",
      "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751?nult=3",
      "retrieved_at": "2026-12-08T19:55:09.427807Z",
      "sha256": "578896409a87aaaab038843609a57a5e1ed610d15cc57ebfb54fe0296ce51176",
      "etag": "\"1796759709:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
      "last_modified": "Tue, 08 Dec 2026 19:55:07 GMT"
    },
    {
      "source": "INE",
      "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751?nult=3",
      "retrieved_at": "2026-12-08T19:55:09.427807Z",
      "sha256": "578896409a87aaaab038843609a57a5e1ed610d15cc57ebfb54fe0296ce51176",
      "etag": "\"1796759709:dtagent103492610201219382NbJ:dtagent103492610201219382NbJ\"",
      "last_modified": "Tue, 08 Dec 2026 19:55:07 GMT"
    }
  ]
}
```

Referencia oficial (solo comparación, no oráculo del servidor): la [nota de prensa del IPC de octubre de 2026](https://www.ine.es/dyngs/Prensa/IPC1026.htm) publica una variación mensual del 0,6 % y anual del 4,9 %. Nuestro 0,641 % mensual es coherente con el 0,6 % oficial, pero **no es la tasa oficial** (el INE la publica con 1 decimal y la calcula sobre índices internos; D-15).

Si citas este resultado: "Elaboración propia con datos extraídos del sitio web del INE: www.ine.es", con el último periodo (2026-10) y la fecha de consulta (2026-12-08).

## 6. Verificar el recibo

El JSON del paso 3 guardado como `recibo.json`:

```bash
uv run estadistica-es-mcp verify recibo.json
```

```json
{"result": "MATCH", "url": "https://servicios.ine.es/wstempus/js/ES/DATOS_SERIE/IPC290751?nult=3", "receipt_retrieved_at": "2026-12-08T19:55:09.427807+00:00", "retrieved_at": "2026-12-08T19:55:46.466402+00:00", "changed": [], "missing": []}
```

Exit 0 (`MATCH`). Si lo repites más adelante puede salir `REVISED` (el INE revisó datos) o `GONE` (la ventana `ultimos` o la serie ya no están); ver la tabla de códigos del [README](../README.md).
