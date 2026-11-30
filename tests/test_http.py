import logging
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient

from wfph_mcp.__main__ import main
from wfph_mcp.config import Settings
from wfph_mcp.http import create_http_app
from wfph_mcp.server import create_server

TOKEN = "test-token-for-http-authentication"


@pytest.mark.parametrize("token", [None, "", " ", "token with spaces", "token\n"])
def test_http_requires_valid_token(token):
    settings = Settings(_env_file=None, http_bearer_token=token)
    with pytest.raises(ValueError, match="HTTP requires WFPH_HTTP_BEARER_TOKEN"):
        create_http_app(create_server(settings), settings)


@pytest.mark.parametrize("method", ["POST", "GET", "DELETE"])
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": "Bearer "},
    ],
)
def test_http_rejects_unauthenticated_requests(method, headers, caplog):
    settings = Settings(_env_file=None, http_bearer_token=TOKEN)
    with (
        TestClient(
            create_http_app(create_server(settings), settings), base_url="http://127.0.0.1:8000"
        ) as client,
        caplog.at_level(logging.DEBUG),
    ):
        response = client.request(method, "/mcp", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Bearer ")
    assert TOKEN not in response.text
    assert TOKEN not in caplog.text


def test_http_authenticated_mcp_roundtrip(caplog):
    settings = Settings(_env_file=None, http_bearer_token=TOKEN)
    headers = {
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/json, text/event-stream",
    }
    with (
        caplog.at_level(logging.DEBUG),
        TestClient(
            create_http_app(create_server(settings), settings), base_url="http://127.0.0.1:8000"
        ) as client,
    ):
        initialized = client.post(
            "/mcp",
            headers=headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "auth-test", "version": "1"},
                },
            },
        )
        assert initialized.status_code == 200
        headers["Mcp-Session-Id"] = initialized.headers["mcp-session-id"]
        ready = client.post(
            "/mcp",
            headers=headers,
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        assert ready.status_code == 202
        tools = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        assert tools.status_code == 200
        assert "list_areas" in tools.text
        denied = client.post(
            "/mcp",
            headers={"Mcp-Session-Id": headers["Mcp-Session-Id"]},
            json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        )
        assert denied.status_code == 401
    assert TOKEN not in caplog.text
    assert TOKEN not in initialized.text + tools.text
    assert TOKEN not in repr(settings)
    assert TOKEN not in settings.model_dump_json()


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_cli_http_fails_without_token(monkeypatch, capsys, host):
    monkeypatch.setattr(
        "wfph_mcp.__main__.get_settings", lambda: Settings(_env_file=None, http_bearer_token=None)
    )
    run = Mock()
    monkeypatch.setattr("uvicorn.run", run)
    with pytest.raises(SystemExit) as exc:
        main(["--transport", "http", "--host", host])
    assert exc.value.code == 2
    assert "HTTP requires WFPH_HTTP_BEARER_TOKEN" in capsys.readouterr().err
    run.assert_not_called()


def test_cli_http_runs_authenticated_app(monkeypatch):
    settings = Settings(_env_file=None, http_bearer_token=TOKEN)
    monkeypatch.setattr("wfph_mcp.__main__.get_settings", lambda: settings)
    run = Mock()
    monkeypatch.setattr("uvicorn.run", run)
    main(["--transport", "http", "--port", "8765"])
    assert run.call_args.kwargs == {"host": "127.0.0.1", "port": 8765, "log_level": "info"}
    with TestClient(run.call_args.args[0], base_url="http://127.0.0.1:8765") as client:
        assert client.post("/mcp").status_code == 401


def test_cli_stdio_does_not_require_token(monkeypatch):
    monkeypatch.setattr(
        "wfph_mcp.__main__.get_settings", lambda: Settings(_env_file=None, http_bearer_token=None)
    )
    server = Mock()
    monkeypatch.setattr("wfph_mcp.server.create_server", lambda settings: server)
    main([])
    server.run.assert_called_once_with("stdio")
