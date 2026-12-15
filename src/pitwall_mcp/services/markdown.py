"""Markdown views of the database for MCP resources.

Resources are read by people (attached in Claude Desktop) and by models, so they are short
Markdown pages: a heading, small tables, and at the end the URIs and tools to go deeper.
Times are UTC; every number comes straight from the database.
"""

from datetime import UTC, datetime

from pitwall_mcp.domain.models import (
    CircuitInfo,
    Coverage,
    DriverStints,
    Season,
    SessionBrief,
    SessionSummary,
)
from pitwall_mcp.services.f1_data import PIT_LANE_OUTLIER_S

COMPOUND_LETTER = {"SOFT": "S", "MEDIUM": "M", "HARD": "H", "INTERMEDIATE": "I", "WET": "W"}


def coverage(data: Coverage) -> str:
    """What the database holds, per season."""
    lines = [
        "# Pit Wall data coverage",
        "",
        "| Season | Race weekends | Sessions | Loaded | Partial | Pending | Failed |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {s.year} | {s.race_weekends} | {s.sessions} | {s.loaded} | {s.partial} | "
        f"{s.pending} | {s.failed} |"
        for s in data.seasons
    ]
    if not data.seasons:
        lines.append("| - | 0 | 0 | 0 | 0 | 0 | 0 |")
    lines += [
        "",
        "Partial: loaded with data-quality warnings. Pending or failed: no data yet.",
        "",
        f"Latest race with data: {_session_line(data.latest_race)}"
        if data.latest_race
        else "No race loaded yet.",
        "",
        "Next: `pitwall://seasons/{year}` for a calendar, `pitwall://sessions/{session_key}` for a race.",
    ]
    return "\n".join(lines) + "\n"


def season(data: Season) -> str:
    """A season's calendar with race winners and session keys."""
    lines = [
        f"# {data.year} season",
        "",
        "| Round | Weekend (UTC) | Event | Circuit | Race session | Winner |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for event in data.events:
        race = str(event.race_session_key) if event.race_session_key else "-"
        status = next(
            (s.load_status for s in event.sessions if s.session_key == event.race_session_key), None
        )
        if status and status not in ("loaded", "partial"):
            race += f" ({status})"
        winner = f"{event.winner} ({event.winner_name})" if event.winner else "-"
        lines.append(
            f"| {event.round or '-'} | {_date(event.date_start)} | {event.event} | "
            f"{event.circuit or '-'} | {race} | {winner} |"
        )
    others = sum(len(e.sessions) - (1 if e.race_session_key else 0) for e in data.events)
    lines += [
        "",
        f"{len(data.events)} weekends; {others} other sessions (qualifying, sprints, practice) "
        "are found with the list_sessions tool.",
        "",
        "Next: `pitwall://sessions/{session_key}` for a race, `pitwall://circuits/{circuit}` for a circuit.",
    ]
    return "\n".join(lines) + "\n"


def circuit(data: CircuitInfo) -> str:
    """A circuit and every race held there."""
    ref = data.circuit
    lines = [
        f"# {ref.name}",
        "",
        f"{ref.location or '-'}, {ref.country or '-'} (`pitwall://circuits/{ref.slug}`)",
        "",
        f"- Races in the database: {len(data.races)}",
        f"- Races with a safety car or VSC: {data.races_with_neutralisation} of {len(data.races)}",
        f"- Median pit lane time: {_seconds(data.median_pit_lane_s)} "
        f"(stops over {PIT_LANE_OUTLIER_S} s left out)",
        "",
        "| Year | Event | Session | Winner | Laps | SC | VSC | Median pit lane |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {r.year} | {r.event} | {r.session_key} | {r.winner or '-'} | {r.laps or '-'} | "
        f"{r.safety_cars} | {r.virtual_safety_cars} | {_seconds(r.median_pit_lane_s)} |"
        for r in data.races
    ]
    lines += [
        "",
        "Pit lane time is entry to exit of the pit lane, so it includes the stop itself.",
    ]
    return "\n".join(lines) + "\n"


def session(data: SessionBrief) -> str:
    """One session: classification with strategies, safety cars, fastest lap and weather."""
    results, info = data.results, data.results.session
    stints = {d.driver_number: d for d in data.stints.drivers}
    lines = [
        f"# {info.year} {info.event}: {info.session_name}",
        "",
        _session_line(info),
        "",
        "## Classification",
        "",
        "| Pos | Driver | Team | Grid | Gap to winner | Stops | Strategy |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in results.results:
        driver_stints = stints.get(row.driver_number)
        gap = "winner" if row.position == 1 else _gap(row.gap_to_winner_s, row.status)
        lines.append(
            f"| {row.position or '-'} | {row.driver} ({row.driver_number}) | {row.team or '-'} | "
            f"{row.grid_position or 'pit lane'} | {gap} | "
            f"{len(driver_stints.pit_stops) if driver_stints else '-'} | {_strategy(driver_stints)} |"
        )
    periods = results.safety_car_periods
    lines += [
        "",
        "Strategy: S soft, M medium, H hard, I intermediate, W wet; laps of each stint.",
        "",
        "## Race control",
        "",
        "- Safety car periods: "
        + (", ".join(f"{p.kind} laps {p.start_lap}-{p.end_lap or 'end'}" for p in periods) or "none"),
    ]
    if data.fastest_lap:
        fl = data.fastest_lap
        lines.append(
            f"- Fastest lap: {fl.driver}, lap {fl.lap}, {_laptime(fl.lap_time_s)} ({fl.lap_time_s:.3f} s)"
        )
    if data.weather:
        w = data.weather
        rain = "rain at some point" if w.rain else "no rain"
        lines.append(
            f"- Weather: air {_range(w.air_min_c, w.air_max_c)} C, "
            f"track {_range(w.track_min_c, w.track_max_c)} C, {rain}"
        )
    lines += [
        "",
        f"Next: gap_history and compare_drivers with session_key {info.session_key} for lap-by-lap detail.",
    ]
    return "\n".join(lines) + "\n"


# --- formatting ----------------------------------------------------------------------------


def _session_line(info: SessionSummary) -> str:
    return (
        f"Session {info.session_key}: {info.year} {info.event} {info.session_name}, "
        f"{info.circuit or '-'} ({info.country or '-'}), {_date(info.date_start, time=True)} UTC, "
        f"data {info.load_status}."
    )


def _date(value: datetime, *, time: bool = False) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M" if time else "%Y-%m-%d")


def _strategy(driver: DriverStints | None) -> str:
    if not driver or not driver.stints:
        return "-"
    return ", ".join(
        f"{COMPOUND_LETTER.get(s.compound or '', '?')} {s.lap_start}-{s.lap_end}" for s in driver.stints
    )


def _gap(seconds: float | None, status: str) -> str:
    return f"+{seconds:.3f} s" if seconds is not None else status


def _seconds(value: float | None) -> str:
    return f"{value:.1f} s" if value is not None else "-"


def _laptime(seconds: float) -> str:
    minutes, rest = divmod(seconds, 60)
    return f"{int(minutes)}:{rest:06.3f}"


def _range(low: float | None, high: float | None) -> str:
    if low is None or high is None:
        return "-"
    return f"{low:.0f}" if round(low) == round(high) else f"{low:.0f}-{high:.0f}"
