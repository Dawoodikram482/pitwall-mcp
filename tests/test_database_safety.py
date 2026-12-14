"""Read-only access, statement timeouts and database outages."""

from typing import Any

import pytest
from mcp import Client
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from pitwall_mcp.config import Settings
from pitwall_mcp.server import create_server
from pitwall_mcp.services.f1_data import F1Data

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]


def test_every_query_runs_in_a_read_only_transaction(f1: F1Data) -> None:
    with pytest.raises(DBAPIError, match="read-only transaction"), f1._read_only() as conn:
        conn.execute(text("DELETE FROM laps"))


def test_long_queries_are_cancelled(engine: Any) -> None:
    slow = F1Data(engine, statement_timeout_ms=100)

    with pytest.raises(DBAPIError, match="statement timeout"), slow._read_only() as conn:
        conn.execute(text("SELECT pg_sleep(1)"))


async def test_an_unreachable_database_is_a_clear_tool_error() -> None:
    unreachable = create_engine("postgresql+psycopg://nobody:nothing@127.0.0.1:9/none")
    server = create_server(data=F1Data(unreachable), settings=Settings(_env_file=None))

    async with Client(server) as client:
        result = await client.call_tool("list_sessions", {})

    assert result.is_error
    assert "not reachable right now" in result.content[0].text  # type: ignore[union-attr]
