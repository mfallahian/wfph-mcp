"""Authenticated Streamable HTTP using the MCP SDK's bearer middleware."""

from __future__ import annotations

import re
from secrets import compare_digest

from mcp.server.auth.middleware.bearer_auth import BearerAuthBackend, RequireAuthMiddleware
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver import MCPServer
from pydantic import SecretStr
from starlette.applications import Starlette
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.types import Receive, Scope, Send

from .config import Settings


class StaticTokenVerifier:
    def __init__(self, token: SecretStr) -> None:
        self._token = token

    async def verify_token(self, token: str) -> AccessToken | None:
        if not compare_digest(token.encode(), self._token.get_secret_value().encode()):
            return None
        return AccessToken(token=token, client_id="wfph-http", scopes=[])


class RequireHTTPAuthMiddleware(RequireAuthMiddleware):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # The SDK middleware is designed for routes; let app-level lifespan events pass through.
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        await super().__call__(scope, receive, send)


def create_http_app(server: MCPServer, settings: Settings, *, host: str | None = None) -> Starlette:
    token = settings.http_bearer_token
    if token is None or re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token.get_secret_value()) is None:
        raise ValueError(
            "HTTP requires WFPH_HTTP_BEARER_TOKEN (a non-empty RFC 6750 bearer token); "
            "no unauthenticated HTTP mode is supported. Use stdio for local access without a token."
        )
    app = server.streamable_http_app(host=host or settings.http_host)
    app.add_middleware(RequireHTTPAuthMiddleware, required_scopes=[])
    app.add_middleware(AuthenticationMiddleware, backend=BearerAuthBackend(StaticTokenVerifier(token)))
    return app
