"""Graba una respuesta de la API real como fixture con recibo de captura (D-07)."""
import asyncio
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from estadistica_es_mcp.http import make_client

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def slug(url: str) -> str:
    u = urlsplit(url)
    # shortcut: colisiona si dos URLs solo difieren en puntuación; usar sufijo hash si ocurre
    return re.sub(r"[^A-Za-z0-9]+", "_", u.netloc + u.path + "?" + u.query).strip("_")


async def record(url: str, out_dir: Path, transport=None) -> Path:
    async with make_client(transport=transport) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    try:
        body = resp.json() if resp.content.strip() else None  # D-09: SERIE/<inexistente> = 200 vacío
    except ValueError as e:
        raise RuntimeError("body is not JSON") from e
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{slug(url)}.json"
    path.write_text(json.dumps({
        "url": url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "status": resp.status_code,
        "etag": resp.headers.get("etag"),
        "last_modified": resp.headers.get("last-modified"),
        "body": body,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main(argv=None, *, out_dir: Path = FIXTURES, transport=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: record_fixture.py <url>", file=sys.stderr)
        return 1
    try:
        print(asyncio.run(record(args[0], out_dir, transport)))
    except (RuntimeError, ValueError, httpx.HTTPError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
