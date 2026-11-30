"""CLI entry point: ``wfph-mcp [--transport stdio|http]``."""

from __future__ import annotations

import argparse
import logging
import sys

from .config import get_settings


def main(argv: list[str] | None = None) -> None:
    settings = get_settings()
    p = argparse.ArgumentParser(prog="wfph-mcp", description="WFPH photo-assessment MCP server")
    p.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    p.add_argument("--host", default=settings.http_host)
    p.add_argument("--port", type=int, default=settings.http_port)
    args = p.parse_args(argv)

    # Logs go to stderr so they never corrupt the stdio protocol stream.
    logging.basicConfig(
        stream=sys.stderr,
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs full request URLs at INFO, which may include signed-URL tokens.
    logging.getLogger("httpx").setLevel(logging.WARNING)

    from .server import create_server

    server = create_server(settings)
    if args.transport == "stdio":
        server.run("stdio")
    else:
        import uvicorn

        from .http import create_http_app

        try:
            app = create_http_app(server, settings, host=args.host)
        except ValueError as e:
            p.error(str(e))
        uvicorn.run(app, host=args.host, port=args.port, log_level=settings.log_level.lower())


if __name__ == "__main__":
    main()
