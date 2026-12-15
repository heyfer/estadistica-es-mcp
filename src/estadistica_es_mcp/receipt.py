import hashlib
from datetime import datetime
from typing import Literal

import rfc8785
from pydantic import BaseModel, Field


class Receipt(BaseModel):
    source: Literal["INE"]
    url: str
    retrieved_at: datetime  # UTC
    sha256: str  # JSON canónico RFC 8785 de las observaciones normalizadas (D-03)
    etag: str | None
    last_modified: str | None


class Observation(BaseModel):
    series: str
    label: str
    period: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}$")  # "YYYY-MM" (D-09)
    value: float = Field(strict=True)  # int/float; nunca bool ni texto (untrusted-input.md 1)
    unit: str = Field(min_length=1)
    data_type: str | None = Field(min_length=1)
    receipt: Receipt


class IdescatReceipt(BaseModel):
    source: Literal["Idescat"]
    url: str
    retrieved_at: datetime  # UTC
    sha256: str  # RFC 8785 de las observaciones normalizadas (IDESCAT_FIELDS)
    updated: str | None  # campo JSON-stat `updated`: última actualización según Idescat


class IdescatObservation(BaseModel):
    series: str  # dimensiones no temporales "DIM=código;..." en el orden de la tabla
    label: str
    period: str = Field(pattern=r"^[A-Za-z0-9_-]{1,30}$")  # código de la categoría temporal tal cual ("2026")
    value: float = Field(strict=True)
    unit: str | None  # código de la categoría métrica (p. ej. "POP"), si la tabla tiene métrica
    status: str | None  # estado JSON-stat de la celda (p. ej. provisional), tal cual
    receipt: IdescatReceipt


class IdescatResult(BaseModel):
    table: str  # título de la tabla según Idescat
    source: str | None  # texto `source` de Idescat (p. ej. "Idescat, a partir del Padrón continuo del INE.")
    updated: str | None
    observations: list[IdescatObservation]


class Freshness(BaseModel):
    last_period: str
    periodicity: Literal["M", "Q", "A", "other"]
    status: Literal["vigente", "desactualizada", "discontinuada"]  # D-12
    successor_hint: str | None


class SerieResult(BaseModel):
    observations: list[Observation]
    freshness: Freshness


class ErrorBody(BaseModel):
    code: Literal["NOT_FOUND", "CONFIDENTIAL", "UPSTREAM", "INVALID_ARGUMENT"]
    message: str
    allowed: list[str] | None = None  # D-14: valores permitidos como datos, fuera de `message`


INE_FIELDS = ("series", "period", "value", "unit", "data_type")
IDESCAT_FIELDS = ("series", "period", "value", "unit", "status")


def canonical_sha256(observations: list[dict], fields: tuple[str, ...] = INE_FIELDS) -> str:
    rows = sorted(
        ({k: o[k] for k in fields} for o in observations),
        key=lambda o: (o["series"], o["period"]),
    )
    return hashlib.sha256(rfc8785.dumps(rows)).hexdigest()
