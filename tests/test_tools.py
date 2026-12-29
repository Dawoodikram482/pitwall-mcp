"""The five data tools through a real MCP client, against the fixture database.

Fixture: the 23 races of 2026 (sessions only) and full data for Singapore (11388, two VSCs)
and São Paulo (11412). In 2026 Lando Norris races with number 1 and Verstappen with 3.
"""

from typing import Any

import pytest
from mcp import Client
from mcp.types import CallToolResult

pytestmark = [pytest.mark.postgres, pytest.mark.anyio]

SINGAPORE = 11388
SAO_PAULO = 11412


async def call(client: Client, tool: str, **arguments: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, result.content
    content: dict[str, Any] | None = result.structured_content
    assert content is not None
    return content


async def error(client: Client, tool: str, **arguments: Any) -> str:
    result: CallToolResult = await client.call_tool(tool, arguments)
    assert result.is_error
    text: str = result.content[0].text  # type: ignore[union-attr]
    return text


# --- schemas ---------------------------------------------------------------------------


async def test_the_eight_tools_are_listed_with_schemas_and_descriptions(client: Client) -> None:
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}

    assert set(tools) == {
        "list_sessions",
        "get_results",
        "get_stints",
        "gap_history",
        "compare_drivers",
        "pit_loss",
        "simulate_strategy",
        "ask_sql",
    }
    for tool in tools.values():
        assert tool.description
        assert tool.output_schema is not None
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        for name, schema in tool.input_schema["properties"].items():
            assert "description" in schema or "anyOf" in schema, f"{tool.name}.{name} has no description"


# --- list_sessions ---------------------------------------------------------------------


async def test_list_sessions_filters_and_orders_newest_first(client: Client) -> None:
    races = await call(client, "list_sessions", year=2026, session_name="race", limit=50)

    assert races["total_matching"] == 23
    assert not races["truncated"]
    assert races["sessions"][0]["event"] == "Abu Dhabi Grand Prix"
    assert races["sessions"][-1]["event"] == "Australian Grand Prix"


@pytest.mark.parametrize("search", ["Brazil", "Paulo", "interlagos", "São Paulo"])
async def test_list_sessions_matches_event_country_or_circuit(client: Client, search: str) -> None:
    found = await call(client, "list_sessions", event=search)

    assert [s["session_key"] for s in found["sessions"]] == [SAO_PAULO]


async def test_list_sessions_reports_truncation(client: Client) -> None:
    page = await call(client, "list_sessions", limit=5)

    assert len(page["sessions"]) == 5
    assert page["truncated"] is True
    assert page["total_matching"] == 23


async def test_list_sessions_with_no_match_is_an_empty_list(client: Client) -> None:
    assert (await call(client, "list_sessions", event="Atlantis"))["sessions"] == []


# --- get_results -----------------------------------------------------------------------


async def test_get_results_has_the_classification_grid_and_safety_cars(client: Client) -> None:
    results = await call(client, "get_results", session_key=SINGAPORE)
    rows = results["results"]

    winner, second = rows[0], rows[1]
    assert (winner["position"], winner["driver"], winner["grid_position"]) == (1, "VER", 1)
    assert winner["gap_to_winner_s"] == 0.0
    assert (second["driver"], second["gap_to_winner_s"]) == ("LEC", 7.335)
    assert len(rows) == 22
    assert {row["status"] for row in rows} >= {"finished", "DNF"}
    assert results["safety_car_periods"] == [
        {"kind": "VSC", "start_lap": 8, "end_lap": 9},
        {"kind": "VSC", "start_lap": 39, "end_lap": 40},
    ]


async def test_lapped_and_retired_drivers_have_no_gap(client: Client) -> None:
    rows = (await call(client, "get_results", session_key=SINGAPORE))["results"]

    for row in rows:
        if row["status"] != "finished":
            assert row["gap_to_winner_s"] is None


# --- get_stints ------------------------------------------------------------------------


async def test_get_stints_for_one_driver_by_code_any_case(client: Client) -> None:
    stints = await call(client, "get_stints", session_key=SINGAPORE, driver="ham")
    (hamilton,) = stints["drivers"]

    assert hamilton["driver"] == "HAM"
    assert [(s["compound"], s["lap_start"], s["lap_end"], s["laps"]) for s in hamilton["stints"]] == [
        ("MEDIUM", 1, 18, 18),
        ("SOFT", 19, 62, 44),
    ]
    assert hamilton["stints"][1]["tyre_age_at_start"] == 3
    assert hamilton["stints"][1]["tyre_age_at_end"] == 46
    assert hamilton["pit_stops"] == [{"lap": 18, "stop_duration_s": 2.5, "lane_duration_s": 24.048}]


async def test_get_stints_for_every_driver(client: Client) -> None:
    stints = await call(client, "get_stints", session_key=SINGAPORE)

    assert len(stints["drivers"]) == 22


# --- gap_history -----------------------------------------------------------------------


async def test_gap_history_shows_a_pit_stop_and_the_gap_to_a_reference(client: Client) -> None:
    history = await call(
        client,
        "gap_history",
        session_key=SINGAPORE,
        driver="44",
        reference_driver="VER",
        from_lap=17,
        to_lap=19,
    )
    laps = {point["lap"]: point for point in history["laps"]}

    assert (history["driver"], history["reference_driver"]) == ("HAM", "VER")
    assert list(laps) == [17, 18, 19]
    assert laps[18]["pit_in"] is True
    assert laps[19]["pit_out"] is True
    assert (laps[18]["compound"], laps[19]["compound"]) == ("MEDIUM", "SOFT")
    assert laps[19]["position"] > laps[17]["position"]
    assert laps[19]["gap_to_reference_s"] > laps[17]["gap_to_reference_s"]
    assert history["truncated"] is False


async def test_gap_history_marks_safety_car_laps(client: Client) -> None:
    history = await call(client, "gap_history", session_key=SINGAPORE, driver="VER")

    assert len(history["laps"]) == 62
    assert [p["lap"] for p in history["laps"] if p["safety_car"]] == [8, 9, 39, 40]


async def test_gap_history_is_capped_per_call(engine: Any) -> None:
    from pitwall_mcp.config import Settings
    from pitwall_mcp.server import create_server
    from pitwall_mcp.services.f1_data import F1Data

    async with Client(
        create_server(data=F1Data(engine, max_laps=10), settings=Settings(_env_file=None))
    ) as small:
        history = await call(small, "gap_history", session_key=SINGAPORE, driver="VER", from_lap=5)

    assert [p["lap"] for p in history["laps"]] == list(range(5, 15))
    assert history["truncated"] is True


# --- compare_drivers -------------------------------------------------------------------


async def test_compare_drivers_side_by_side(client: Client) -> None:
    comparison = await call(client, "compare_drivers", session_key=SINGAPORE, drivers=["VER", "16", "ham"])
    by_driver = {d["driver"]: d for d in comparison["drivers"]}

    assert list(by_driver) == ["VER", "LEC", "HAM"]
    assert by_driver["VER"]["strategy"] == "SOFT 1-32, MEDIUM 33-62"
    assert (by_driver["LEC"]["pit_stops"], by_driver["VER"]["pit_stops"]) == (2, 1)
    assert by_driver["HAM"]["grid_position"] == 3
    assert by_driver["HAM"]["finish_position"] == 6
    for driver in by_driver.values():
        assert driver["clean_laps"] < driver["laps"]  # lap 1, pit laps and VSC laps excluded
        assert driver["best_lap_s"] <= driver["median_clean_lap_s"]
    assert "safety car" in comparison["clean_lap_definition"]


async def test_compare_drivers_reports_gaps_to_the_first_driver(client: Client) -> None:
    comparison = await call(client, "compare_drivers", session_key=SINGAPORE, drivers=["VER", "LEC", "HAM"])
    ver, lec, ham = comparison["drivers"]

    assert comparison["reference_driver"] == "VER"
    assert ver["versus_first"] is None
    for other in (lec, ham):
        gaps = other["versus_first"]
        assert gaps["driver"] == "VER"
        assert gaps["median_clean_lap_delta_s"] == round(
            other["median_clean_lap_s"] - ver["median_clean_lap_s"], 3
        )
        assert gaps["best_lap_delta_s"] == round(other["best_lap_s"] - ver["best_lap_s"], 3)
        assert gaps["finish_position_delta"] == other["finish_position"] - ver["finish_position"]
        assert gaps["grid_position_delta"] == other["grid_position"] - ver["grid_position"]
    assert ham["versus_first"]["finish_position_delta"] == 5  # P6 against P1


# --- errors ----------------------------------------------------------------------------


async def test_unknown_session_tells_the_model_what_to_do(client: Client) -> None:
    message = await error(client, "get_results", session_key=999)

    assert "There is no session 999" in message
    assert "list_sessions" in message


async def test_a_session_without_data_is_refused(client: Client, engine: Any) -> None:
    from sqlalchemy import text

    with engine.begin() as conn:  # a session that is known but not loaded yet
        conn.execute(
            text(
                "INSERT INTO sessions"
                " (session_key, meeting_key, session_type, session_name, date_start, load_status)"
                " SELECT 1, meeting_key, 'Race', 'Race', date_start, 'pending'"
                " FROM sessions WHERE session_key = 11388"
            )
        )
    try:
        message = await error(client, "get_results", session_key=1)
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sessions WHERE session_key = 1"))

    assert message.endswith("has no data loaded yet (status: pending).")


async def test_unknown_driver_lists_the_drivers(client: Client) -> None:
    message = await error(client, "get_stints", session_key=SINGAPORE, driver="XYZ")

    assert "No driver 'XYZ' in session 11388" in message
    assert "NOR (1)" in message
    assert "VER (3)" in message


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        (
            "gap_history",
            {"session_key": SINGAPORE, "driver": "VER", "from_lap": 30, "to_lap": 10},
            "before from_lap",
        ),
        ("compare_drivers", {"session_key": SINGAPORE, "drivers": ["NOR", "1"]}, "same driver"),
        ("compare_drivers", {"session_key": SINGAPORE, "drivers": ["NOR"]}, "at least 2"),
        ("list_sessions", {"limit": 500}, "less than or equal to 50"),
        ("get_results", {"session_key": "eleven"}, "valid integer"),
    ],
)
async def test_bad_arguments_are_tool_errors(
    client: Client, tool: str, arguments: dict[str, Any], expected: str
) -> None:
    assert expected in await error(client, tool, **arguments)


async def test_no_stack_traces_reach_the_client(client: Client) -> None:
    message = await error(client, "get_results", session_key=999)

    assert "Traceback" not in message
    assert "sqlalchemy" not in message.lower()
