"""Resources, the race debrief prompt and argument completion.

Resources are Markdown pages a person can attach in Claude Desktop, or a model can read, to
start from context instead of tool calls: what the database holds, a season's calendar, a race
and a circuit. The ``race_debrief`` prompt turns "Singapore 2026" into a grounded debrief:
it embeds the race page and tells the model which tools to call and how to use the numbers.

Static resources and completions get no request context in the MCP SDK, so everything here
reaches the database through ``DataSource``, which the server's lifespan fills in.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Annotated, TypeVar

import anyio
from agent_core import get_logger
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.prompts.base import Message, UserMessage
from mcp.shared.exceptions import MCPError
from mcp.types import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    Completion,
    CompletionArgument,
    CompletionContext,
    EmbeddedResource,
    PromptReference,
    ResourceTemplateReference,
    TextResourceContents,
)
from pydantic import Field
from sqlalchemy.exc import SQLAlchemyError

from pitwall_mcp.domain.errors import F1DataError
from pitwall_mcp.domain.slugs import slugify
from pitwall_mcp.services import markdown
from pitwall_mcp.services.f1_data import F1Data

log = get_logger(__name__)
T = TypeVar("T")

DATABASE_DOWN = "The Pit Wall database is not reachable right now. Try again in a minute."
MARKDOWN = "text/markdown"
MAX_COMPLETIONS = 100  # the MCP limit per completion response

COVERAGE_URI = "pitwall://coverage"
SEASON_URI = "pitwall://seasons/{year}"
SESSION_URI = "pitwall://sessions/{session_key}"
CIRCUIT_URI = "pitwall://circuits/{circuit}"


@dataclass
class DataSource:
    """The F1Data of the running server; set by the lifespan, read by resources and prompts."""

    f1: F1Data | None = None

    async def query(self, what: str, call: Callable[[F1Data], T]) -> T:
        """Run a blocking query in a worker thread; failures become MCP errors with clear text."""
        if self.f1 is None:  # pragma: no cover - the lifespan always runs first
            raise MCPError(INTERNAL_ERROR, "The server is still starting. Try again.")
        try:
            return await anyio.to_thread.run_sync(partial(call, self.f1))
        except F1DataError as exc:
            log.info("request refused", what=what, reason=str(exc))
            raise MCPError(INVALID_PARAMS, str(exc)) from exc
        except SQLAlchemyError as exc:
            log.exception("database error", what=what)
            raise MCPError(INTERNAL_ERROR, DATABASE_DOWN) from exc


def register(server: MCPServer[F1Data], source: DataSource) -> None:
    """Add the resources, the prompt and argument completion to ``server``."""
    _resources(server, source)
    _prompts(server, source)
    _completions(server, source)


def _resources(server: MCPServer[F1Data], source: DataSource) -> None:
    @server.resource(COVERAGE_URI, name="coverage", title="Data coverage", mime_type=MARKDOWN)
    async def coverage() -> str:
        """Which seasons and sessions are in the database, and the latest race with data."""
        return markdown.coverage(await source.query("coverage", F1Data.coverage))

    @server.resource(SEASON_URI, name="season", title="Season calendar", mime_type=MARKDOWN)
    async def season(year: str) -> str:
        """A season's race weekends with race session keys and winners."""
        number = _int(year, "year")
        return markdown.season(await source.query("season", lambda f1: f1.season(number)))

    @server.resource(
        SESSION_URI,
        name="session",
        title="Session summary",
        mime_type=MARKDOWN,
        description="A session's classification with grid, gaps, stops and tyre strategy per driver, "
        "safety car periods, fastest lap and weather.",
    )
    async def session(session_key: str) -> str:
        key = _int(session_key, "session_key")
        return markdown.session(await source.query("session", lambda f1: f1.session_brief(key)))

    @server.resource(
        CIRCUIT_URI,
        name="circuit",
        title="Circuit",
        mime_type=MARKDOWN,
        description='A circuit (e.g. "interlagos" or "spa-francorchamps"): every race held there with '
        "winner, laps, safety cars and median pit lane time.",
    )
    async def circuit(circuit: str) -> str:
        return markdown.circuit(await source.query("circuit", lambda f1: f1.circuit(circuit)))


DEBRIEF_INSTRUCTIONS = """\
Write a post-race debrief of this race for a Formula 1 strategy engineer. The race summary
above is your starting point; get everything else from the Pit Wall tools.

Gather first:
1. get_stints for the whole field, to see who stopped when and on which tyres.
2. gap_history for the drivers whose result changed through strategy: compare their position
   and gap before and after their stops, and around every safety car or VSC.
3. compare_drivers for the podium{focus_tools}.
4. pit_loss for what a stop cost under green and under neutralisations.
5. simulate_strategy for each key decision you judge: the obvious alternative (stopping a
   few laps earlier or later, one stop fewer or more, the other compound) against what the
   driver really did.

Then write, in this order:
- **Headline**: one sentence on what decided the race.
- **Result**: the podium and the biggest gains and losses from the grid.
- **How it unfolded**: the race in 3 to 5 short paragraphs, lap by lap where it matters.
- **Strategy verdicts**: for each key decision (an early or late stop, an undercut, stopping
  under a VSC, a one-stop against a two-stop), say whether it worked, with the time difference
  simulate_strategy found and its main caveat.
{focus_section}- **Pace**: median clean-lap pace of the front runners.

Rules:
- Every number (gap, lap, time, position) must come from a tool result or the summary above.
  If you do not have a number, say so; do not estimate it.
- Name laps and give gaps in seconds with one decimal.
- Be honest about uncertainty: data marked "partial" may be missing laps or stints.
"""


def _prompts(server: MCPServer[F1Data], source: DataSource) -> None:
    @server.prompt(
        name="race_debrief",
        title="Race debrief",
        description="A grounded post-race debrief: what decided the race, strategy verdicts with numbers, "
        "and optionally one driver's race in detail.",
    )
    async def race_debrief(
        race: Annotated[
            str, Field(description='The race: a name and year ("Singapore 2026") or a session key ("11388").')
        ],
        driver: Annotated[
            str | None, Field(description="Optional driver to focus on (number or code, e.g. HAM).")
        ] = None,
    ) -> list[Message]:
        """Embed the race summary, then ask for a debrief built from tool calls."""

        def brief(f1: F1Data) -> tuple[int, str, str | None]:
            key = f1.find_race(race)
            code = f1.driver_code(key, driver) if driver else None
            return key, markdown.session(f1.session_brief(key)), code

        key, page, code = await source.query("race_debrief", brief)
        focus_tools = (
            f", and compare_drivers and gap_history for {code} against the drivers around them"
            if code
            else ""
        )
        focus_section = (
            f"- **{code}'s race**: start, stops, tyre choices, gaps to the cars around them, and what "
            "a different strategy might have changed.\n"
            if code
            else ""
        )
        resource = EmbeddedResource(
            type="resource",
            resource=TextResourceContents(uri=f"pitwall://sessions/{key}", mime_type=MARKDOWN, text=page),
        )
        return [
            UserMessage(resource),
            UserMessage(DEBRIEF_INSTRUCTIONS.format(focus_tools=focus_tools, focus_section=focus_section)),
        ]


def _completions(server: MCPServer[F1Data], source: DataSource) -> None:
    async def complete(
        ref: PromptReference | ResourceTemplateReference,
        argument: CompletionArgument,
        context: CompletionContext | None,
    ) -> Completion | None:
        typed = argument.value.strip().lower()
        values: list[str] | None = None
        if isinstance(ref, ResourceTemplateReference):
            if ref.uri == CIRCUIT_URI and argument.name == "circuit":
                values = [c.slug for c in await source.query("complete", F1Data.circuits)]
            elif ref.uri == SEASON_URI and argument.name == "year":
                values = [str(y) for y in await source.query("complete", F1Data.years)]
            elif ref.uri == SESSION_URI and argument.name == "session_key":
                values = [str(r.session_key) for r in await source.query("complete", F1Data.races)]
        elif ref.name == "race_debrief":
            if argument.name == "race":
                values = [_race_label(r.event, r.year) for r in await source.query("complete", F1Data.races)]
                return _completion([v for v in values if slugify(typed) in slugify(v)])
            if argument.name == "driver":
                race = (context.arguments or {}).get("race") if context else None
                if not race:
                    return None
                values = await source.query("complete", lambda f1: f1.driver_codes(f1.find_race(race)))
        if values is None:
            return None
        return _completion([v for v in values if v.lower().startswith(typed)])

    # Registered by call, not as a decorator: the SDK's decorator is untyped.
    server.completion()(complete)  # type: ignore[no-untyped-call]


def _completion(values: list[str]) -> Completion:
    return Completion(
        values=values[:MAX_COMPLETIONS], total=len(values), has_more=len(values) > MAX_COMPLETIONS
    )


def _race_label(event: str, year: int) -> str:
    """Turn ("Singapore Grand Prix", 2026) into "Singapore 2026", which find_race accepts."""
    return f"{event.removesuffix(' Grand Prix')} {year}"


def _int(value: str, name: str) -> int:
    if not value.isdigit():
        raise MCPError(INVALID_PARAMS, f"{name} must be a number, got '{value}'.")
    return int(value)
