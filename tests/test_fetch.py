from pathlib import Path

import httpx
import pytest

from wfph_mcp.config import Settings
from wfph_mcp.fetch import FetchError, PhotoFetcher, redact


def resolver_for(mapping: dict[str, list[str]]):
    async def resolve(host: str, port: int) -> list[str]:
        return mapping.get(host, [])

    return resolve


def fetcher(handler, mapping=None, **kw) -> PhotoFetcher:
    s = Settings(_env_file=None, **kw)
    return PhotoFetcher(
        s,
        transport=httpx.MockTransport(handler),
        resolver=resolver_for(mapping or {"photos.example.com": ["93.184.216.34"]}),
    )


def ok_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=b"IMG")


async def test_https_fetch_ok():
    assert await fetcher(ok_handler).fetch("https://photos.example.com/a.jpg?sig=secret") == b"IMG"


@pytest.mark.parametrize(
    "url",
    [
        "http://photos.example.com/a.jpg",
        "ftp://photos.example.com/a.jpg",
        "https://user:pw@photos.example.com/a.jpg",
        "https://127.0.0.1/a.jpg",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/a.jpg",
        "https://[::1]/a.jpg",
        "https://[::ffff:127.0.0.1]/a.jpg",
    ],
)
async def test_rejects_unsafe_urls(url):
    with pytest.raises(FetchError):
        await fetcher(ok_handler).fetch(url)


async def test_rejects_hostname_resolving_to_private_ip():
    f = fetcher(ok_handler, mapping={"evil.example.com": ["192.168.1.10"]})
    with pytest.raises(FetchError, match="non-public"):
        await f.fetch("https://evil.example.com/a.jpg")


async def test_redirect_to_private_ip_blocked():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://10.1.2.3/x.jpg"})

    with pytest.raises(FetchError, match="non-public"):
        await fetcher(handler).fetch("https://photos.example.com/a.jpg")


async def test_redirect_followed_and_limited():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/final.jpg":
            return httpx.Response(200, content=b"OK")
        return httpx.Response(302, headers={"location": "/final.jpg"})

    assert await fetcher(handler).fetch("https://photos.example.com/a.jpg") == b"OK"

    def loop(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/again"})

    with pytest.raises(FetchError, match="too many redirects"):
        await fetcher(loop).fetch("https://photos.example.com/a.jpg")


async def test_size_limit():
    def big(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 2048)

    with pytest.raises(FetchError, match="exceeds"):
        await fetcher(big, max_image_bytes=1024).fetch("https://photos.example.com/a.jpg")


async def test_allowed_hosts():
    f = fetcher(ok_handler, allowed_hosts="cdn.example.org")
    with pytest.raises(FetchError, match="ALLOWED_HOSTS"):
        await f.fetch("https://photos.example.com/a.jpg")
    f = fetcher(ok_handler, allowed_hosts="example.com")
    assert await f.fetch("https://photos.example.com/a.jpg") == b"IMG"


async def test_http_error_status():
    with pytest.raises(FetchError, match="HTTP 404"):
        await fetcher(lambda r: httpx.Response(404)).fetch("https://photos.example.com/a.jpg?token=abc")


def test_redact_strips_query_and_credentials():
    assert redact("https://u:p@h.com/a.jpg?sig=1#f") == "https://h.com/a.jpg"


async def test_local_files_disabled_by_default(tmp_path: Path):
    p = tmp_path / "a.jpg"
    p.write_bytes(b"X")
    with pytest.raises(FetchError, match="disabled"):
        await fetcher(ok_handler).fetch(str(p))
    with pytest.raises(FetchError, match="disabled"):
        await fetcher(ok_handler).fetch(p.as_uri())


async def test_local_files_enabled_within_root(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a b.jpg").write_bytes(b"X")
    (tmp_path / "secret.jpg").write_bytes(b"S")
    f = fetcher(ok_handler, allow_local_files=True, local_files_root=root)
    assert await f.fetch(str(root / "a b.jpg")) == b"X"
    assert await f.fetch((root / "a b.jpg").as_uri()) == b"X"
    with pytest.raises(FetchError, match="outside"):
        await f.fetch(str(root / ".." / "secret.jpg"))
    with pytest.raises(FetchError, match="outside"):
        await f.fetch(str(tmp_path / "secret.jpg"))
    with pytest.raises(FetchError, match="remote host"):
        await f.fetch("file://otherhost/etc/passwd")


def test_local_root_required():
    with pytest.raises(ValueError):
        Settings(_env_file=None, allow_local_files=True)
