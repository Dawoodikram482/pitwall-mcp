"""Markdown views: edge cases that need no database."""

from datetime import UTC, datetime

from pitwall_mcp.domain.models import (
    CalendarEntry,
    Coverage,
    ResultRow,
    Season,
    SessionBrief,
    SessionRef,
    SessionResults,
    SessionSummary,
    StintList,
    WeatherSummary,
)
from pitwall_mcp.domain.slugs import slugify
from pitwall_mcp.services import markdown

START = datetime(2026, 11, 8, 17, 0, tzinfo=UTC)
SESSION = SessionSummary(
    session_key=1,
    year=2026,
    event="Test Grand Prix",
    session_name="Race",
    date_start=START,
    load_status="partial",
)


def test_an_empty_database() -> None:
    page = markdown.coverage(Coverage(seasons=[], latest_race=None))

    assert "| - | 0 | 0 | 0 | 0 | 0 | 0 |" in page
    assert "No race loaded yet." in page


def test_a_race_without_data_shows_its_status() -> None:
    entry = CalendarEntry(
        round=1,
        event="Test Grand Prix",
        country=None,
        circuit=None,
        circuit_slug=None,
        date_start=START,
        sessions=[SessionRef(session_key=1, session_name="Race", load_status="pending")],
        race_session_key=1,
        winner=None,
        winner_name=None,
    )

    page = markdown.season(Season(year=2026, events=[entry]))

    assert "| 1 | 2026-11-08 | Test Grand Prix | - | 1 (pending) | - |" in page


def test_a_session_without_stints_lap_times_or_weather() -> None:
    row = ResultRow(
        position=None, driver_number=5, driver="BOR", name="Gabriel BORTOLETO", team=None,
        grid_position=None, laps=0, status="DNS", gap_to_winner_s=None, points=None,
    )  # fmt: skip
    brief = SessionBrief(
        results=SessionResults(session=SESSION, results=[row], safety_car_periods=[]),
        stints=StintList(session=SESSION, drivers=[]),
        fastest_lap=None,
        weather=WeatherSummary(air_min_c=None, air_max_c=None, track_min_c=20.4, track_max_c=20.4, rain=True),
    )

    page = markdown.session(brief)

    assert "| - | BOR (5) | - | pit lane | DNS | - | - |" in page
    assert "- Safety car periods: none" in page
    assert "Fastest lap" not in page
    assert "- Weather: air - C, track 20 C, rain at some point" in page


def test_slugs_are_ascii_and_hyphenated() -> None:
    assert slugify("Montréal") == "montreal"
    assert slugify("Yas Marina Circuit") == "yas-marina-circuit"
    assert slugify("  Spa-Francorchamps ") == "spa-francorchamps"
