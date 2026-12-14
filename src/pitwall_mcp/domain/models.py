"""What the tools return. Field descriptions are written for the LLM that reads them.

Every number comes from the database, never from a model: the agent's rule is "numbers
come from tools". Times are seconds; laps are 1-based; positions are 1 = leading.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Output(BaseModel):
    """Base of every tool output: immutable."""

    model_config = ConfigDict(frozen=True)


class SessionSummary(Output):
    """One session (practice, qualifying, sprint or race) of a race weekend."""

    session_key: int = Field(description="Id to pass to the other tools.")
    year: int
    event: str = Field(description='Race weekend name, e.g. "Singapore Grand Prix".')
    country: str | None = None
    circuit: str | None = Field(default=None, description='Short circuit name, e.g. "Singapore".')
    session_name: str = Field(description='"Race", "Qualifying", "Sprint", "Practice 1", ...')
    date_start: datetime = Field(description="Start time, UTC.")
    load_status: str = Field(
        description='"loaded" (complete), "partial" (loaded with data-quality warnings), '
        '"pending" or "failed" (no data yet).'
    )


class SessionList(Output):
    """Sessions matching the filters, newest first."""

    sessions: list[SessionSummary]
    total_matching: int = Field(description="How many sessions match, before the limit.")
    truncated: bool = Field(description="True when more sessions match than were returned.")


class SafetyCarPeriod(Output):
    """A safety car (SC) or virtual safety car (VSC) period."""

    kind: Literal["SC", "VSC"]
    start_lap: int
    end_lap: int | None = Field(description="None if the session ended under it.")


class ResultRow(Output):
    """One driver's classification."""

    position: int | None = Field(description="Final position; None if not classified.")
    driver_number: int
    driver: str = Field(description='Three-letter code, e.g. "NOR".')
    name: str
    team: str | None = None
    grid_position: int | None = Field(default=None, description="Starting position, if known.")
    laps: int | None = Field(default=None, description="Laps completed.")
    status: str = Field(description='"finished", "+1 lap", "+2 laps", "DNF", "DNS" or "DSQ".')
    gap_to_winner_s: float | None = Field(
        default=None, description="Seconds behind the winner; None when lapped or not finished."
    )
    points: float | None = None


class SessionResults(Output):
    """Classification of a session, with its safety car periods."""

    session: SessionSummary
    results: list[ResultRow]
    safety_car_periods: list[SafetyCarPeriod]


class StintInfo(Output):
    """One run on a set of tyres."""

    stint_number: int
    compound: str | None = Field(description='"SOFT", "MEDIUM", "HARD", "INTERMEDIATE" or "WET".')
    lap_start: int
    lap_end: int
    laps: int = Field(description="Laps in the stint.")
    tyre_age_at_start: int | None = Field(description="Laps already on the tyres when fitted (0 = new).")
    tyre_age_at_end: int | None


class PitStopInfo(Output):
    """One pit stop. ``lap`` is the in-lap."""

    lap: int
    stop_duration_s: float | None = Field(description="Time stationary in the box.")
    lane_duration_s: float | None = Field(description="Pit lane entry to exit.")


class DriverStints(Output):
    """A driver's tyre strategy."""

    driver_number: int
    driver: str
    name: str
    team: str | None = None
    stints: list[StintInfo]
    pit_stops: list[PitStopInfo]


class StintList(Output):
    """Tyre strategies in a session."""

    session: SessionSummary
    drivers: list[DriverStints]


class GapPoint(Output):
    """A driver's state at the end of one lap."""

    lap: int
    position: int | None = None
    gap_to_leader_s: float | None = Field(default=None, description="None when lapped.")
    laps_down: int | None = Field(default=None, description="Laps behind the leader; 0 on the lead lap.")
    interval_s: float | None = Field(default=None, description="Gap to the car directly ahead.")
    gap_to_reference_s: float | None = Field(
        default=None,
        description="Seconds behind the reference driver (negative = ahead); only with a reference "
        "driver and when both are on the lead lap.",
    )
    lap_time_s: float | None = None
    compound: str | None = None
    tyre_age: int | None = None
    pit_in: bool = Field(default=False, description="The driver pitted at the end of this lap.")
    pit_out: bool = Field(default=False, description="The lap started in the pit lane.")
    safety_car: Literal["SC", "VSC"] | None = Field(default=None, description="SC or VSC during this lap.")


class GapHistory(Output):
    """Lap-by-lap gaps for one driver, optionally relative to another driver."""

    session: SessionSummary
    driver: str
    reference_driver: str | None = None
    laps: list[GapPoint]
    truncated: bool = Field(description="True when the lap range was cut to the maximum per call.")


class DriverSummary(Output):
    """One driver's race in numbers."""

    driver_number: int
    driver: str
    name: str
    team: str | None = None
    grid_position: int | None = None
    finish_position: int | None = None
    status: str = Field(description='"finished", "+1 lap", "DNF", "DNS" or "DSQ".')
    laps: int = Field(description="Laps with timing data.")
    best_lap_s: float | None = None
    best_lap_number: int | None = None
    median_clean_lap_s: float | None = Field(
        default=None, description="Median of clean laps: the race pace figure to compare."
    )
    clean_laps: int = Field(description="Laps used for the median.")
    pit_stops: int
    total_pit_lane_s: float | None = Field(default=None, description="Sum of pit lane times.")
    strategy: str = Field(description='Compounds with lap ranges, e.g. "MEDIUM 1-24, HARD 25-62".')


class DriverComparison(Output):
    """Side-by-side numbers for two to four drivers in one session."""

    session: SessionSummary
    drivers: list[DriverSummary]
    clean_lap_definition: str = Field(description="Which laps count as clean for the median pace.")


# --- resources ---------------------------------------------------------------------------
# What the resources render to Markdown. They are not tool outputs, so the descriptions are
# for developers, not for the model.


class SeasonCount(Output):
    """How much of one season is in the database."""

    year: int
    race_weekends: int
    sessions: int
    loaded: int
    partial: int
    pending: int
    failed: int


class Coverage(Output):
    """What the database holds: per season, plus the newest race with data."""

    seasons: list[SeasonCount]
    latest_race: SessionSummary | None


class SessionRef(Output):
    """A session of a race weekend, as listed in a season calendar."""

    session_key: int
    session_name: str
    load_status: str


class CalendarEntry(Output):
    """One race weekend of a season."""

    round: int | None = Field(description="Round number; None for weekends without a race (testing).")
    event: str
    country: str | None
    circuit: str | None
    circuit_slug: str | None
    date_start: datetime
    sessions: list[SessionRef]
    race_session_key: int | None
    winner: str | None = Field(description="Race winner's code, when the race is loaded.")
    winner_name: str | None


class Season(Output):
    """A season's calendar."""

    year: int
    events: list[CalendarEntry]


class CircuitRef(Output):
    """A circuit, for listings and argument completion."""

    slug: str = Field(description='URI-safe name, e.g. "spa-francorchamps".')
    name: str
    country: str | None
    location: str | None


class CircuitRace(Output):
    """One race held at a circuit."""

    year: int
    event: str
    session_key: int
    load_status: str
    winner: str | None
    laps: int | None
    safety_cars: int
    virtual_safety_cars: int
    median_pit_lane_s: float | None = Field(description="Median pit lane time of the race's stops.")


class CircuitInfo(Output):
    """A circuit and every race of it in the database."""

    circuit: CircuitRef
    races: list[CircuitRace]
    median_pit_lane_s: float | None = Field(description="Median pit lane time over all its races.")
    races_with_neutralisation: int = Field(description="Races with at least one SC or VSC.")


class FastestLap(Output):
    """The fastest lap of a session."""

    driver: str
    lap: int
    lap_time_s: float


class WeatherSummary(Output):
    """Weather over a session: ranges and whether it rained at all."""

    air_min_c: float | None
    air_max_c: float | None
    track_min_c: float | None
    track_max_c: float | None
    rain: bool | None


class SessionBrief(Output):
    """Everything the session resource shows."""

    results: SessionResults
    stints: StintList
    fastest_lap: FastestLap | None
    weather: WeatherSummary | None
