"""Photo fetching with SSRF guards (HTTPS) and opt-in local file access."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import httpx

from .config import Settings

Resolver = Callable[[str, int], Awaitable[list[str]]]


class FetchError(ValueError):
    """Raised when a photo reference is rejected or cannot be retrieved."""


async def default_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list({info[4][0] for info in infos})


def redact(ref: str) -> str:
    """Strip query/fragment/userinfo (signed URL tokens) for logs and outputs."""
    parts = urlsplit(ref)
    if parts.scheme in ("http", "https"):
        netloc = parts.hostname or ""
        if parts.port:
            netloc += f":{parts.port}"
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    return ref


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%", 1)[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not (addr.is_multicast or addr.is_reserved or addr.is_link_local)


def _host_allowed(host: str, allowed: list[str]) -> bool:
    if not allowed:
        return True
    host = host.lower().rstrip(".")
    return any(
        host == a or (a.startswith(".") and host.endswith(a)) or host.endswith("." + a) for a in allowed
    )


class PhotoFetcher:
    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._resolver = resolver or default_resolver

    def is_local_ref(self, ref: str) -> bool:
        return ref.startswith("file://") or ref.startswith("/") or ref.startswith("~")

    async def fetch(self, ref: str) -> bytes:
        ref = ref.strip()
        if self.is_local_ref(ref):
            return await asyncio.to_thread(self._read_local, ref)
        return await self._fetch_url(ref)

    # ----------------------------------------------------------- local files
    def _read_local(self, ref: str) -> bytes:
        s = self.settings
        if not s.allow_local_files or s.local_files_root is None:
            raise FetchError(
                "local file paths are disabled (set WFPH_ALLOW_LOCAL_FILES=true and WFPH_LOCAL_FILES_ROOT)"
            )
        if ref.startswith("file://"):
            parts = urlsplit(ref)
            if parts.netloc not in ("", "localhost"):
                raise FetchError("file:// URIs must not specify a remote host")
            path = Path(unquote(parts.path))
        else:
            path = Path(ref).expanduser()
        root = s.local_files_root.expanduser().resolve()
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise FetchError("local path is outside WFPH_LOCAL_FILES_ROOT")
        if not resolved.is_file():
            raise FetchError("local file not found")
        if resolved.stat().st_size > s.max_image_bytes:
            raise FetchError("image exceeds WFPH_MAX_IMAGE_BYTES")
        return resolved.read_bytes()

    # ----------------------------------------------------------- remote URLs
    async def _validate_url(self, url: str) -> None:
        parts = urlsplit(url)
        allowed_schemes = {"https", "http"} if self.settings.allow_http else {"https"}
        if parts.scheme not in allowed_schemes:
            raise FetchError(f"URL scheme {parts.scheme or '(none)'!r} not allowed; use HTTPS")
        if parts.username or parts.password:
            raise FetchError("URLs with embedded credentials are not allowed")
        host = parts.hostname
        if not host:
            raise FetchError("URL has no host")
        if not _host_allowed(host, self.settings.allowed_hosts):
            raise FetchError(f"host {host!r} is not in WFPH_ALLOWED_HOSTS")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        try:
            ips = [host] if _looks_like_ip(host) else await self._resolver(host, port)
        except OSError as e:
            raise FetchError(f"cannot resolve host {host!r}") from e
        if not ips:
            raise FetchError(f"cannot resolve host {host!r}")
        for ip in ips:
            if not _is_public(ip):
                raise FetchError(f"host {host!r} resolves to a non-public address")

    async def _fetch_url(self, url: str) -> bytes:
        s = self.settings
        async with httpx.AsyncClient(
            transport=self._transport,
            follow_redirects=False,
            timeout=s.fetch_timeout_s,
            headers={"User-Agent": "wfph-mcp/0.1", "Accept": "image/*"},
        ) as client:
            current = url
            for _ in range(s.max_redirects + 1):
                await self._validate_url(current)
                async with client.stream("GET", current) as resp:
                    if resp.is_redirect:
                        loc = resp.headers.get("location")
                        if not loc:
                            raise FetchError("redirect without Location header")
                        current = urljoin(current, loc)
                        continue
                    if resp.status_code != 200:
                        raise FetchError(f"HTTP {resp.status_code} fetching {redact(current)}")
                    declared = resp.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > s.max_image_bytes:
                        raise FetchError("image exceeds WFPH_MAX_IMAGE_BYTES")
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > s.max_image_bytes:
                            raise FetchError("image exceeds WFPH_MAX_IMAGE_BYTES")
                    return bytes(buf)
            raise FetchError("too many redirects")


def _looks_like_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False
