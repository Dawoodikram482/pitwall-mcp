"""The pit_loss and simulate_strategy tools through a real MCP client, on the fixture races."""

from typing import Any

import pytest
from mcp import Client
from sqlalchemy import create_engine

from pitwall_mcp.config import Settings
from pitwall_mcp.server import create_server
from pitwall_mcp.services.f1_data import F1Data

from .test_tools import call, error

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]

SINGAPORE = 11388
SAO_PAULO = 11412
ONE_STOP = [{"compound": "SOFT", "laps": 28}, {"compound": "MEDIUM", "laps": 34}]


async def test_both_tools_are_listed_read_only_with_schemas(client: Client) -> None:
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    for name in ("pit_loss", "simulate_strategy"):
        annotations = tools[name].annotations
        assert annotations is not None
        assert annotations.read_only_hint is True
        assert tools[name].output_schema is not None
    stints = tools["simulate_strategy"].input_schema["properties"]["stints"]
    assert (stints["minItems"], stints["maxItems"]) == (1, 5)
    assert "add up to the race distance" in stints["description"]


async def test_pit_loss_of_singapore(client: Client) -> None:
    result = await call(client, "pit_loss", session_key=SINGAPORE)

    assert result["measured"]["green_s"] == pytest.approx(24.18, abs=0.01)
    assert result["measured"]["vsc_s"] == pytest.approx(17.59, abs=0.01)
    assert result["measured"]["sc_s"] is None
    assert result["used"]["sc_s"] is not None  # filled from the packaged priors
    assert result["used"]["source"].startswith("green, VSC from this race; SC from the median of")
    assert result["stops_measured"] == {"green": 19, "VSC": 3, "SC": 0}
    cheapest = result["stops"][0]
    assert (cheapest["driver"], cheapest["lap"], cheapest["condition"]) == ("LEC", 39, "VSC")
    assert result["circuit_history"] is None  # the fixture has one Singapore race
    assert any("SC figure used comes from the median of" in note for note in result["notes"])


async def test_leclerc_one_stop_in_singapore(client: Client) -> None:
    result = await call(client, "simulate_strategy", session_key=SINGAPORE, driver="lec", stints=ONE_STOP)

    assert result["driver"] == "LEC"
    assert result["alternative"]["strategy"] == "SOFT 1-28, MEDIUM 29-62"
    assert result["actual"]["strategy"] == "SOFT 1-24, MEDIUM 25-39, SOFT 40-62"
    assert 0 < result["delta_s"] < 5
    assert result["verdict"].startswith("The plan is 1.7 s slower than what LEC really did")
    assert result["verdict"].endswith("which would still have finished P2.")
    assert result["estimated_position"] == 2
    assert result["real_position"] == 2
    assert result["estimated_gap_to_leader_s"] > 0
    assert [s["condition"] for s in result["actual"]["stops"]] == ["green", "VSC, as in the race"]
    assert {c["compound"]: c["source"] for c in result["compounds"]} == {"MEDIUM": "race", "SOFT": "race"}
    assert -0.1 < result["fuel_s_per_lap"] < 0
    assert any("traffic" in note for note in result["notes"])


async def test_a_plan_using_a_compound_from_the_priors_says_so(client: Client) -> None:
    hard = [{"compound": "SOFT", "laps": 20}, {"compound": "HARD", "laps": 42}]

    result = await call(client, "simulate_strategy", session_key=SINGAPORE, driver="44", stints=hard)

    sources = {c["compound"]: c["source"] for c in result["compounds"]}
    assert sources["HARD"] != "race"
    assert any("HARD parameters come from" in note for note in result["notes"])


async def test_a_change_of_position_is_in_the_verdict(client: Client) -> None:
    # Norris (P4) stopping on lap 10 and running mediums to the end loses a place.
    plan = [{"compound": "SOFT", "laps": 10}, {"compound": "MEDIUM", "laps": 52}]

    result = await call(client, "simulate_strategy", session_key=SINGAPORE, driver="NOR", stints=plan)

    assert result["delta_s"] > 5
    assert (result["real_position"], result["estimated_position"]) == (4, 5)
    assert result["verdict"].endswith("which would have finished about P5 instead of P4.")


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (
            {"session_key": SAO_PAULO, "driver": "NOR", "stints": [{"compound": "SOFT", "laps": 71}]},
            "dry running only",
        ),
        (
            {"session_key": SINGAPORE, "driver": "LEC", "stints": [{"compound": "WET", "laps": 62}]},
            "Input should be",
        ),
        (
            {"session_key": SINGAPORE, "driver": "LEC", "stints": [{"compound": "SOFT", "laps": 30}]},
            "the race was 62",
        ),
        ({"session_key": SINGAPORE, "driver": "XYZ", "stints": ONE_STOP}, "No driver 'XYZ'"),
        ({"session_key": 999, "driver": "LEC", "stints": ONE_STOP}, "There is no session 999"),
        ({"session_key": SINGAPORE, "driver": "LEC", "stints": []}, "at least 1 item"),
    ],
)
async def test_simulate_strategy_errors(client: Client, arguments: dict[str, Any], expected: str) -> None:
    assert expected in await error(client, "simulate_strategy", **arguments)


async def test_pit_loss_errors(client: Client) -> None:
    assert "There is no session 999" in await error(client, "pit_loss", session_key=999)


async def test_strategy_tools_report_a_database_outage() -> None:
    down = F1Data(create_engine("postgresql+psycopg://nobody:nothing@127.0.0.1:9/none"))
    async with Client(create_server(data=down, settings=Settings(_env_file=None))) as client:
        message = await error(
            client, "simulate_strategy", session_key=SINGAPORE, driver="LEC", stints=ONE_STOP
        )
    assert "not reachable right now" in message
