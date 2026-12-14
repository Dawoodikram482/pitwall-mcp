"""Settings, read from the environment and an optional ``.env`` file."""

from functools import lru_cache

from agent_core import AgentSettings
from pydantic import Field, PostgresDsn

DEFAULT_DATABASE_URL = "postgresql+psycopg://pitwall:pitwall@localhost:5432/pitwall"


class Settings(AgentSettings):
    """Configuration for the MCP server.

    Extends agent-core's settings (``SERVICE_NAME``, ``ENVIRONMENT``, ``LOG_LEVEL``,
    ``LOG_FORMAT``, ``LANGFUSE_*``).
    """

    service_name: str = "pitwall-mcp"
    database_url: PostgresDsn = PostgresDsn(DEFAULT_DATABASE_URL)
    """Postgres URL; use a read-only role (sql/read_only_role.sql)."""
    max_laps_per_call: int = Field(default=100, ge=1, le=200)
    """Most laps ``gap_history`` returns in one call."""
    statement_timeout_ms: int = Field(default=5000, ge=100)
    """Longest a single query may run."""
    host: str = "127.0.0.1"
    """Address the HTTP transport binds to (Docker sets 0.0.0.0)."""
    port: int = Field(default=8000, ge=1, le=65535)


@lru_cache
def get_settings() -> Settings:
    """The settings, loaded once per process."""
    return Settings()
