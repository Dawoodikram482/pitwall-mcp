"""Resources, the race_debrief prompt and argument completion, through a real MCP client.

Fixture: the 2026 calendar plus full data for Singapore (11388) and São Paulo (11412).
"""

from typing import Any

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp.types import EmbeddedResource, PromptReference, ResourceTemplateReference, TextContent
from sqlalchemy import create_engine

from pitwall_mcp.config import Settings
from pitwall_mcp.server import create_server
from pitwall_mcp.services.f1_data import F1Data

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]

SINGAPORE = 11388
SAO_PAULO = 11412


async def read(client: Client, uri: str) -> str:
    result = await client.read_resource(uri)
    (content,) = result.contents
    assert content.mime_type == "text/markdown"
    text: str = content.text  # type: ignore[union-attr]
    return text


async def read_error(client: Client, uri: str) -> str:
    with pytest.raises(MCPError) as caught:
        await client.read_resource(uri)
    return caught.value.message


async def complete(
    client: Client, ref: Any, name: str, value: str, context: dict[str, str] | None = None
) -> list[str]:
    result = await client.complete(ref, {"name": name, "value": value}, context_arguments=context)
    return result.completion.values


CIRCUIT = ResourceTemplateReference(type="ref/resource", uri="pitwall://circuits/{circuit}")
SEASON = ResourceTemplateReference(type="ref/resource", uri="pitwall://seasons/{year}")
SESSION = ResourceTemplateReference(type="ref/resource", uri="pitwall://sessions/{session_key}")
DEBRIEF = PromptReference(type="ref/prompt", name="race_debrief")


# --- listing -----------------------------------------------------------------------------


async def test_resources_templates_and_prompt_are_listed(client: Client) -> None:
    resources = (await client.list_resources()).resources
    templates = (await client.list_resource_templates()).resource_templates
    (prompt,) = (await client.list_prompts()).prompts

    assert [str(r.uri) for r in resources] == ["pitwall://coverage"]
    assert sorted(t.uri_template for t in templates) == [
        "pitwall://circuits/{circuit}",
        "pitwall://seasons/{year}",
        "pitwall://sessions/{session_key}",
    ]
    assert all(t.description and t.mime_type == "text/markdown" for t in templates)
    assert prompt.name == "race_debrief"
    assert [(a.name, a.required) for a in prompt.arguments or []] == [("race", True), ("driver", False)]


# --- resources ---------------------------------------------------------------------------


async def test_coverage(client: Client) -> None:
    page = await read(client, "pitwall://coverage")

    assert "| 2026 | 23 | 23 |" in page
    assert "Latest race with data: Session 11436: 2026 Abu Dhabi Grand Prix" in page


async def test_season_calendar_with_rounds_and_winners(client: Client) -> None:
    page = await read(client, "pitwall://seasons/2026")

    assert page.startswith("# 2026 season")
    assert "| 17 | 2026-10-09 | Singapore Grand Prix | Singapore | 11388 | VER (Max VERSTAPPEN) |" in page
    assert "| 1 | 2026-03-06 | Australian Grand Prix | Melbourne | 11234 | - |" in page  # no data in fixture


async def test_session_summary(client: Client) -> None:
    page = await read(client, f"pitwall://sessions/{SINGAPORE}")

    assert page.startswith("# 2026 Singapore Grand Prix: Race")
    assert "| 1 | VER (3) | Red Bull Racing | 1 | winner | 1 | S 1-32, M 33-62 |" in page
    assert "| 6 | HAM (44) | Ferrari | 3 | +53.188 s | 1 | M 1-18, S 19-62 |" in page
    assert "- Safety car periods: VSC laps 8-9, VSC laps 39-40" in page
    assert "- Fastest lap: LEC, lap 41, 1:35.202 (95.202 s)" in page
    assert "- Weather: air 30-31 C, track 40-45 C, no rain" in page  # the 0.0 sensor reading is ignored


@pytest.mark.parametrize(
    ("name", "slug"), [("spa", "spa-francorchamps"), ("Brazil", "interlagos"), ("singapore", "singapore")]
)
async def test_circuit_by_slug_name_or_country(client: Client, name: str, slug: str) -> None:
    page = await read(client, f"pitwall://circuits/{name}")

    assert f"(`pitwall://circuits/{slug}`)" in page


async def test_circuit_history(client: Client) -> None:
    page = await read(client, "pitwall://circuits/interlagos")

    assert page.startswith("# Interlagos")
    assert "| 2026 | São Paulo Grand Prix | 11412 | NOR | 71 | 0 | 0 | 24.5 s |" in page
    assert "- Median pit lane time: 24.5 s" in page


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("pitwall://sessions/999", "There is no session 999"),
        ("pitwall://sessions/abc", "session_key must be a number"),
        ("pitwall://seasons/1999", "There is no 1999 season in the database. Seasons: 2026."),
        ("pitwall://circuits/united-states", "matches several circuits: austin (Austin), las-vegas"),
        ("pitwall://circuits/atlantis", "No circuit 'atlantis' in the database. Circuits: austin,"),
    ],
)
async def test_resource_errors_say_what_to_do(client: Client, uri: str, expected: str) -> None:
    assert expected in await read_error(client, uri)


# --- prompt ------------------------------------------------------------------------------


@pytest.mark.parametrize("race", ["Singapore 2026", "singapore", str(SINGAPORE)])
async def test_race_debrief_embeds_the_race_summary(client: Client, race: str) -> None:
    prompt = await client.get_prompt("race_debrief", {"race": race})
    summary, instructions = prompt.messages

    assert isinstance(summary.content, EmbeddedResource)
    assert str(summary.content.resource.uri) == f"pitwall://sessions/{SINGAPORE}"
    assert summary.content.resource.text.startswith("# 2026 Singapore Grand Prix: Race")  # type: ignore[union-attr]
    assert isinstance(instructions.content, TextContent)
    assert "get_stints" in instructions.content.text
    assert "must come from a tool result" in instructions.content.text
    assert "'s race" not in instructions.content.text


async def test_race_debrief_without_accents_and_with_a_focus_driver(client: Client) -> None:
    prompt = await client.get_prompt("race_debrief", {"race": "Sao Paulo 2026", "driver": "1"})
    summary, instructions = prompt.messages

    assert str(summary.content.resource.uri) == f"pitwall://sessions/{SAO_PAULO}"  # type: ignore[union-attr]
    assert "**NOR's race**" in instructions.content.text  # type: ignore[union-attr]
    assert "gap_history for NOR" in instructions.content.text  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"race": "Atlantis 2026"}, "No race matches 'Atlantis 2026'"),
        (
            {"race": "Singapore 2026", "driver": "XYZ"},
            "No driver 'XYZ' in session 11388. Drivers in this session",
        ),
    ],
)
async def test_race_debrief_errors(client: Client, arguments: dict[str, str], expected: str) -> None:
    with pytest.raises(MCPError, match=expected):
        await client.get_prompt("race_debrief", arguments)


# --- completion --------------------------------------------------------------------------


async def test_completion_of_resource_arguments(client: Client) -> None:
    assert await complete(client, CIRCUIT, "circuit", "mo") == ["monte-carlo", "montreal", "monza"]
    assert await complete(client, SEASON, "year", "20") == ["2026"]
    assert await complete(client, SESSION, "session_key", "1141") == ["11412"]


async def test_completion_of_the_debrief_race_ignores_accents(client: Client) -> None:
    assert await complete(client, DEBRIEF, "race", "sao") == ["São Paulo 2026"]
    newest_first = await complete(client, DEBRIEF, "race", "")
    assert newest_first[:2] == ["Abu Dhabi 2026", "Qatar 2026"]
    assert len(newest_first) == 23


async def test_completion_of_the_debrief_driver_uses_the_chosen_race(client: Client) -> None:
    assert await complete(client, DEBRIEF, "driver", "l", {"race": "Singapore 2026"}) == ["LEC", "LAW", "LIN"]
    assert await complete(client, DEBRIEF, "driver", "l") == []  # no race chosen yet


async def test_unknown_arguments_complete_to_nothing(client: Client) -> None:
    other = ResourceTemplateReference(type="ref/resource", uri="pitwall://other/{x}")

    assert await complete(client, other, "x", "a") == []
    assert await complete(client, CIRCUIT, "year", "2") == []


# --- outages -----------------------------------------------------------------------------


async def test_database_outage_in_resources_and_prompts() -> None:
    down = F1Data(create_engine("postgresql+psycopg://nobody:nothing@127.0.0.1:9/none"))
    async with Client(create_server(data=down, settings=Settings(_env_file=None))) as client:
        assert "not reachable right now" in await read_error(client, "pitwall://coverage")
        with pytest.raises(MCPError, match="not reachable right now"):
            await client.get_prompt("race_debrief", {"race": "Singapore 2026"})
