"""Shared test fixtures."""

import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import psycopg
import pytest
from mcp import Client
from sqlalchemy import Engine, create_engine

from pitwall_mcp.config import Settings
from pitwall_mcp.server import create_server
from pitwall_mcp.services.f1_data import F1Data

# --- the fixture database -------------------------------------------------------------

FIXTURE_SQL = Path(__file__).parent / "fixtures" / "pitwall.sql"


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """A Postgres for the tests, which wipe it: never point this at real data.

    1. ``TEST_DATABASE_URL`` when set (your own throwaway database);
    2. otherwise a throwaway Postgres 16 started with Testcontainers (needs Docker running);
    3. otherwise the database tests are skipped.
    """
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
    try:
        from testcontainers.community.postgres import PostgresContainer

        container = PostgresContainer("postgres:16-alpine", driver="psycopg")
        container.start()
    except Exception as exc:
        pytest.skip(f"no TEST_DATABASE_URL and no Docker for Testcontainers ({type(exc).__name__})")
    try:
        yield container.get_connection_url()
    finally:
        container.stop()


def load_fixture(database_url: str) -> None:
    """Recreate the public schema and load tests/fixtures/pitwall.sql (DDL plus COPY blocks)."""
    url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS public CASCADE")
        conn.execute("CREATE SCHEMA public")
        statement: list[str] = []
        lines = iter(FIXTURE_SQL.read_text(encoding="utf-8").splitlines())
        for line in lines:
            if line.startswith("--") or not line.strip():
                continue
            if line.startswith("COPY "):
                with conn.cursor().copy(line.removesuffix(";")) as copy:
                    for data in lines:
                        if data == "\\.":
                            break
                        copy.write(data + "\n")
                continue
            statement.append(line)
            if line.rstrip().endswith(";"):
                conn.execute("\n".join(statement))
                statement = []


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    """An engine on the loaded fixture database, shared by the whole test session."""
    load_fixture(database_url)
    engine = create_engine(database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def f1(engine: Engine) -> F1Data:
    return F1Data(engine)


@pytest.fixture
def anyio_backend() -> str:
    """Async tests run on asyncio, through anyio's pytest plugin (same task for fixtures)."""
    return "asyncio"


@pytest.fixture
async def client(f1: F1Data) -> AsyncIterator[Client]:
    """An MCP client connected in-process to a server over the fixture database."""
    async with Client(create_server(data=f1, settings=Settings(_env_file=None))) as connected:
        yield connected
