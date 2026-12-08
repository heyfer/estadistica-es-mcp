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


def canonical_sha256(observations: list[dict]) -> str:
    rows = sorted(
        ({k: o[k] for k in ("series", "period", "value", "unit", "data_type")} for o in observations),
        key=lambda o: (o["series"], o["period"]),
    )
    return hashlib.sha256(rfc8785.dumps(rows)).hexdigest()
