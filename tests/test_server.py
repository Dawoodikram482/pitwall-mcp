"""Server wiring that needs no database: /health, instructions and the lifespan."""

import httpx
import pytest
from mcp import Client

from pitwall_mcp import __version__
from pitwall_mcp.config import Settings
from pitwall_mcp.server import create_server

pytestmark = pytest.mark.anyio

SETTINGS = Settings(_env_file=None, database_url="postgresql+psycopg://nobody@127.0.0.1:9/none")


async def test_health_answers_without_touching_the_database() -> None:
    app = create_server(settings=SETTINGS).streamable_http_app()
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        response = await http.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


async def test_the_server_tells_the_model_how_to_use_the_tools() -> None:
    async with Client(create_server(settings=SETTINGS)) as client:
        instructions = client.instructions

    assert instructions is not None
    assert "list_sessions" in instructions


async def test_the_lifespan_builds_its_own_data_access_from_settings() -> None:
    async with Client(create_server(settings=SETTINGS)) as client:
        result = await client.call_tool("list_sessions", {})

    assert result.is_error
    assert "not reachable right now" in result.content[0].text  # type: ignore[union-attr]
