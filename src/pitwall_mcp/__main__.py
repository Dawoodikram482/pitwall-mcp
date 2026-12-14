"""Command line: ``pitwall-mcp`` (stdio, for Claude Desktop) or ``pitwall-mcp --http``."""

import argparse
import sys
from collections.abc import Sequence

from agent_core import SettingsError, bootstrap

from pitwall_mcp.config import Settings, get_settings
from pitwall_mcp.server import create_server


def main(argv: Sequence[str] | None = None) -> int:
    """Start the server over stdio (default) or streamable HTTP; returns the exit code."""
    parser = argparse.ArgumentParser(prog="pitwall-mcp", description="Pit Wall MCP server")
    parser.add_argument(
        "--http", action="store_true", help="serve streamable HTTP on HOST:PORT at /mcp instead of stdio"
    )
    args = parser.parse_args(argv)
    try:
        bootstrap(Settings)  # logs go to standard error, which stdio leaves free
    except SettingsError as exc:
        print(exc, file=sys.stderr)
        return 2
    get_settings.cache_clear()
    settings = get_settings()
    server = create_server(settings=settings)
    if args.http:
        server.run("streamable-http", host=settings.host, port=settings.port)
    else:
        server.run("stdio")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
