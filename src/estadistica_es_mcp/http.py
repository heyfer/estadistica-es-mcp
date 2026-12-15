import asyncio
import time
from datetime import datetime, timezone

import httpx

ALLOWED_HOSTS = frozenset({"servicios.ine.es", "api.idescat.cat"})  # D-08: INE + Idescat (idescat_tabla)
NOTARY_HOSTS = ALLOWED_HOSTS  # el CLI verify (notario) consulta los mismos hosts
SOURCE_NAMES = {"servicios.ine.es": "INE", "api.idescat.cat": "Idescat"}  # para mensajes fijos


class HostNotAllowed(ValueError):
    pass


def _host_check(hosts: frozenset[str]):
    async def check(request: httpx.Request) -> None:
        if request.url.scheme != "https" or request.url.host not in hosts:
            raise HostNotAllowed(f"{request.url.scheme}://{request.url.host} not allowed")
    return check


def make_client(hosts: frozenset[str] = ALLOWED_HOSTS, **kwargs) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=False,
        event_hooks={"request": [_host_check(hosts)]},
        **kwargs,
    )


sleep = asyncio.sleep  # parcheables en tests
monotonic = time.monotonic
transport: httpx.AsyncBaseTransport | None = None  # los tests inyectan un MockTransport


class UpstreamError(Exception):
    """Fallo de la fuente (INE o Idescat); el mensaje sale de plantillas fijas, nunca del texto remoto (A3/RN-09)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # HTTP no-200; None si fue error de red/formato


TTL = 3600.0  # D-11
MIN_GAP = 0.2  # A5: 5 req/s
BACKOFF = (0.5, 1.0, 2.0)  # RN-07: 3 reintentos tras el primer intento, solo en 5xx

# shortcut: dict sin tope, purga expirados al insertar; LRU si crece
_cache: dict[str, tuple[float, tuple]] = {}
_lock: asyncio.Lock | None = None  # ligado a un loop: reset() por test; prod = un solo loop stdio
_last = float("-inf")


def reset() -> None:
    global _lock, _last
    _cache.clear()
    _lock, _last = None, float("-inf")


async def _throttle() -> None:
    global _lock, _last
    _lock = _lock or asyncio.Lock()
    async with _lock:
        wait = _last + MIN_GAP - monotonic()
        if wait > 0:
            await sleep(wait)
        _last = monotonic()


async def _fetch(url: str, hosts: frozenset[str]) -> tuple:
    name = SOURCE_NAMES.get(httpx.URL(url).host, "fuente")
    async with make_client(hosts, transport=transport) as client:
        for attempt in range(len(BACKOFF) + 1):
            await _throttle()
            try:
                resp = await client.get(url)
            except (HostNotAllowed, httpx.HTTPError):  # incluye DecodingError
                raise UpstreamError(f"{name} no disponible (error de red)") from None
            if resp.status_code >= 500 and attempt < len(BACKOFF):
                await sleep(BACKOFF[attempt])
                continue
            if resp.status_code != 200:
                raise UpstreamError(f"{name} no disponible (HTTP {resp.status_code})", resp.status_code)
            try:
                body = resp.json() if resp.content.strip() else None
            except ValueError:
                raise UpstreamError(f"respuesta de {name} no es JSON") from None
            return body, resp.headers.get("etag"), resp.headers.get("last-modified"), datetime.now(timezone.utc)


async def get_json(url: str, hosts: frozenset[str] = ALLOWED_HOSTS) -> tuple:
    """(body|None, etag, last_modified, retrieved_at); caché por URL con TTL (D-11)."""
    hit = _cache.get(url)
    if hit and hit[0] > monotonic():
        return hit[1]
    result = await _fetch(url, hosts)
    now = monotonic()
    for k in [k for k, (exp, _) in _cache.items() if exp <= now]:
        del _cache[k]
    _cache[url] = (now + TTL, result)
    return result
