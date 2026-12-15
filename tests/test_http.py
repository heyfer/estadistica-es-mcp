import httpx
import pytest

from estadistica_es_mcp.http import HostNotAllowed, make_client


def test_client_defaults():
    c = make_client()
    assert c.timeout == httpx.Timeout(15.0)
    assert c.follow_redirects is False


@pytest.mark.parametrize("url", [
    "https://evil.com/x",
    "http://servicios.ine.es/x",
    "https://servicios.ine.es@evil.com/",
    "http://api.idescat.cat/x",
    "https://www.idescat.cat/x",  # D-08: solo la API, no la web
])
async def test_rejects(url):
    async with make_client() as c:
        with pytest.raises(HostNotAllowed):
            await c.get(url)


@pytest.mark.parametrize("url", ["https://servicios.ine.es/x", "https://api.idescat.cat/x"])
async def test_allowed_host_passes(url):
    async with make_client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as c:
        assert (await c.get(url)).status_code == 200


async def test_notary_hosts_allow_idescat():
    from estadistica_es_mcp.http import NOTARY_HOSTS
    ok = httpx.MockTransport(lambda r: httpx.Response(200))
    async with make_client(NOTARY_HOSTS, transport=ok) as c:
        assert (await c.get("https://api.idescat.cat/x")).status_code == 200
        with pytest.raises(HostNotAllowed):
            await c.get("https://evil.com/x")
