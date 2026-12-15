"""The Pit Wall MCP server: read-only, typed tools over F1 session data.

Every tool validates its arguments against a schema, answers with a typed result (structured
content plus a JSON text copy), and reports anticipated problems (unknown session or driver,
data not loaded, database down) as tool errors with a message that says what to do next.
Crashes reach the client only as "Error executing tool <name>"; details stay in the server log.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import Annotated, TypeVar, cast

import anyio
from agent_core import get_logger
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError
from starlette.requests import Request
from starlette.responses import JSONResponse

from pitwall_mcp import __version__
from pitwall_mcp.catalog import DATABASE_DOWN, DataSource, register
from pitwall_mcp.config import Settings, get_settings
from pitwall_mcp.domain.errors import F1DataError
from pitwall_mcp.domain.models import DriverComparison, GapHistory, SessionList, SessionResults, StintList
from pitwall_mcp.services.f1_data import F1Data

log = get_logger(__name__)
T = TypeVar("T")

INSTRUCTIONS = """\
Pit Wall: Formula 1 race data from 2023 onwards (laps, tyre stints, pit stops, gaps, results).
Start with list_sessions to find a session_key (filter by year, event and session name), then
use get_results, get_stints, gap_history or compare_drivers. Drivers can be given by number
("4") or three-letter code ("NOR"). Times are in seconds; laps start at 1. Quote the numbers
these tools return rather than estimating them.
Resources give context to read first: pitwall://coverage (what data exists),
pitwall://seasons/{year}, pitwall://sessions/{session_key} and pitwall://circuits/{circuit}.
The race_debrief prompt writes a grounded post-race debrief."""

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)

SessionKey = Annotated[int, Field(description="Session id from list_sessions, e.g. 11388.", ge=1)]
Driver = Annotated[str, Field(description='Driver number ("4") or three-letter code ("NOR").', min_length=1)]


def make_engine(settings: Settings) -> Engine:
    """Engine for the configured database; ``pool_pre_ping`` survives a sleeping free database."""
    return create_engine(str(settings.database_url), pool_pre_ping=True, pool_size=5, max_overflow=5)


def create_server(data: F1Data | None = None, settings: Settings | None = None) -> MCPServer[F1Data]:
    """Build the MCP server. Tests pass ``data``; otherwise it connects using the settings."""
    settings = settings or get_settings()
    source = DataSource()

    @asynccontextmanager
    async def lifespan(_: MCPServer[F1Data]) -> AsyncIterator[F1Data]:
        if data is not None:
            source.f1 = data
            yield data
            return
        engine = make_engine(settings)
        source.f1 = F1Data(
            engine,
            max_laps=settings.max_laps_per_call,
            statement_timeout_ms=settings.statement_timeout_ms,
        )
        try:
            yield source.f1
        finally:
            source.f1 = None
            engine.dispose()

    server: MCPServer[F1Data] = MCPServer(
        "pitwall",
        title="Pit Wall",
        version=__version__,
        instructions=INSTRUCTIONS,
        lifespan=lifespan,
    )

    async def run(ctx: Context, tool: str, query: Callable[[F1Data], T]) -> T:
        """Run a blocking query in a worker thread and turn known failures into tool errors."""
        f1 = cast(F1Data, ctx.request_context.lifespan_context)
        try:
            return await anyio.to_thread.run_sync(partial(query, f1))
        except F1DataError as exc:
            log.info("tool refused", tool=tool, reason=str(exc))
            raise ToolError(str(exc)) from exc
        except SQLAlchemyError as exc:
            log.exception("database error", tool=tool)
            raise ToolError(DATABASE_DOWN) from exc

    @server.tool(annotations=READ_ONLY)
    async def list_sessions(
        ctx: Context,
        year: Annotated[int | None, Field(description="Season, e.g. 2026.", ge=2023, le=2100)] = None,
        event: Annotated[
            str | None,
            Field(description='Part of the event, country or circuit name, e.g. "Monaco" or "Brazil".'),
        ] = None,
        session_name: Annotated[
            str | None,
            Field(description='"Race", "Qualifying", "Sprint", "Sprint Qualifying" or "Practice 1".'),
        ] = None,
        limit: Annotated[int, Field(description="Most sessions to return.", ge=1, le=50)] = 20,
    ) -> SessionList:
        """Find sessions (practice, qualifying, sprint, race) and their session_key, newest first.

        Use this first: every other tool needs a session_key. Check load_status: only "loaded"
        and "partial" sessions have data.
        """
        return await run(ctx, "list_sessions", lambda f1: f1.list_sessions(year, event, session_name, limit))

    @server.tool(annotations=READ_ONLY)
    async def get_results(ctx: Context, session_key: SessionKey) -> SessionResults:
        """Final classification of a session, plus its safety car periods.

        Per driver: position, grid position, laps, status (finished, lapped, DNF, DNS, DSQ),
        gap to the winner in seconds and points.
        """
        return await run(ctx, "get_results", lambda f1: f1.get_results(session_key))

    @server.tool(annotations=READ_ONLY)
    async def get_stints(
        ctx: Context,
        session_key: SessionKey,
        driver: Annotated[
            str | None, Field(description="One driver (number or code); all drivers if omitted.")
        ] = None,
    ) -> StintList:
        """Tyre strategy and pit stops, for one driver or every driver.

        Each stint's compound, lap range, length and tyre age, and every pit stop with its
        stationary time and pit lane time.
        """
        return await run(ctx, "get_stints", lambda f1: f1.get_stints(session_key, driver))

    @server.tool(annotations=READ_ONLY)
    async def gap_history(
        ctx: Context,
        session_key: SessionKey,
        driver: Driver,
        reference_driver: Annotated[
            str | None,
            Field(description="Optional second driver to measure the gap against (number or code)."),
        ] = None,
        from_lap: Annotated[int, Field(description="First lap.", ge=1)] = 1,
        to_lap: Annotated[int | None, Field(description="Last lap; at most 100 laps per call.", ge=1)] = None,
    ) -> GapHistory:
        """Lap-by-lap position and gaps for one driver; use it for undercuts, overcuts and battles.

        Each lap: position, gap to the leader, interval to the car ahead, lap time, compound,
        tyre age, pit-in and pit-out flags and safety car. With reference_driver, also the gap
        to that driver in seconds (negative = ahead).
        """
        return await run(
            ctx,
            "gap_history",
            lambda f1: f1.gap_history(session_key, driver, reference_driver, from_lap, to_lap),
        )

    @server.tool(annotations=READ_ONLY)
    async def compare_drivers(
        ctx: Context,
        session_key: SessionKey,
        drivers: Annotated[
            list[str],
            Field(
                description='Two to four drivers, by number or code, e.g. ["NOR", "PIA"].',
                min_length=2,
                max_length=4,
            ),
        ],
    ) -> DriverComparison:
        """Compare two to four drivers in one session side by side.

        Grid and finish, best lap, median clean-lap pace, pit stops, total pit lane time and
        tyre strategy.
        """
        return await run(ctx, "compare_drivers", lambda f1: f1.compare_drivers(session_key, drivers))

    async def health(_: Request) -> JSONResponse:
        """Liveness for the HTTP transport (Docker and Cloud Run health checks)."""
        return JSONResponse({"status": "ok", "version": __version__})

    # Registered by call, not as a decorator: the SDK's decorator is untyped.
    server.custom_route("/health", methods=["GET"], include_in_schema=False)(health)

    register(server, source)

    return server
