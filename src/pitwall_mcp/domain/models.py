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


class VersusFirst(Output):
    """One driver's gaps to the first driver compared: this driver minus the first.

    Negative means quicker (less time) or ahead (a smaller position number).
    """

    driver: str = Field(description="The first driver compared, the reference.")
    median_clean_lap_delta_s: float | None = Field(
        default=None, description="Median clean lap minus the reference's; negative = quicker."
    )
    best_lap_delta_s: float | None = Field(default=None, description="Best lap minus the reference's.")
    total_pit_lane_delta_s: float | None = Field(
        default=None,
        description="Total pit lane time minus the reference's; negative = less time in the lane.",
    )
    finish_position_delta: int | None = Field(
        default=None, description="Finish position minus the reference's; negative = finished ahead."
    )
    grid_position_delta: int | None = Field(
        default=None, description="Grid position minus the reference's; negative = started ahead."
    )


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
    versus_first: VersusFirst | None = Field(
        default=None, description="Gaps to the first driver compared; null for the first driver itself."
    )


class DriverComparison(Output):
    """Side-by-side numbers for two to four drivers in one session."""

    session: SessionSummary
    reference_driver: str = Field(description="The first driver given; every versus_first gap is to them.")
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


# --- strategy tools ----------------------------------------------------------------------------

DryCompound = Literal["SOFT", "MEDIUM", "HARD"]


class StintInput(BaseModel):
    """One stint of a plan to simulate."""

    model_config = ConfigDict(frozen=True)

    compound: DryCompound = Field(description="SOFT, MEDIUM or HARD. Wet tyres are not modelled.")
    laps: int = Field(ge=1, le=100, description="Laps on this set, including the in-lap of a stop.")
    tyre_age_at_start: int | None = Field(
        default=None,
        ge=0,
        le=60,
        description="Laps already on the set. Omit for a new set; for the first stint, omitting keeps "
        "the age of the set the driver really started on, when the compound matches.",
    )


class PitLossSummary(Output):
    """Time lost to one pit stop, per track condition, in seconds."""

    green_s: float | None = Field(description="Under green flag.")
    vsc_s: float | None = Field(description="Under a virtual safety car.")
    sc_s: float | None = Field(description="Under a safety car.")
    source: str = Field(description="Where the numbers come from.")


class StopLossInfo(Output):
    """One measured stop."""

    driver: str
    lap: int = Field(description="The in-lap.")
    condition: str = Field(description="green, VSC or SC.")
    loss_s: float = Field(description="Time lost against not stopping, in seconds.")


class PitLossResult(Output):
    """What a pit stop costs in this race, measured from its real stops."""

    session: SessionSummary
    measured: PitLossSummary = Field(description="Medians of this race's own stops (None: too few stops).")
    used: PitLossSummary = Field(
        description="What simulate_strategy uses: the race's own numbers, gaps filled from the circuit's "
        "other races and then the median of all races."
    )
    circuit_history: PitLossSummary | None = Field(description="The same circuit in other seasons, if any.")
    stops_measured: dict[str, int] = Field(description="Number of measured stops per condition.")
    stops: list[StopLossInfo] = Field(description="The measured stops, cheapest first (at most 40).")
    notes: list[str]


class SimulatedStintInfo(Output):
    """A stint as simulated."""

    compound: str
    lap_start: int
    lap_end: int
    laps: int
    tyre_age_at_start: int
    time_s: float = Field(description="Total time of the stint's laps, without stop losses.")


class SimulatedStopInfo(Output):
    """A stop as simulated."""

    lap: int = Field(description="The in-lap.")
    condition: str = Field(
        description="green, VSC, SC, red flag, or 'as in the race' when reusing the real stop."
    )
    loss_s: float


class PlanResult(Output):
    """One plan simulated over the full race distance."""

    stints: list[SimulatedStintInfo]
    stops: list[SimulatedStopInfo]
    total_s: float = Field(description="Simulated race time in seconds.")
    strategy: str = Field(description='Compact form, e.g. "SOFT 1-28, MEDIUM 29-62".')


class CompoundUsed(Output):
    """The tyre parameters the simulation used."""

    compound: str
    offset_s: float = Field(description="Pace of a new set against a new medium (negative is faster).")
    degradation_s_per_lap: float = Field(description="Seconds lost per lap of tyre age.")
    source: str = Field(
        description='"race" when fitted from this race; otherwise where the values came from.'
    )


class StrategySimulation(Output):
    """An alternative plan against what the driver really did, from the deterministic model."""

    session: SessionSummary
    driver: str
    alternative: PlanResult
    actual: PlanResult = Field(description="The driver's real strategy, simulated with the same model.")
    delta_s: float = Field(description="alternative - actual in seconds; negative means the plan is faster.")
    verdict: str = Field(description="One sentence summarising the comparison.")
    real_race_time_s: float | None = Field(
        description="Sum of the driver's real lap times, if they finished."
    )
    model_error_s: float | None = Field(
        description="Simulated actual minus real race time: how well the model replays this driver's race."
    )
    estimated_race_time_s: float | None = Field(description="Real race time plus delta_s.")
    estimated_position: int | None = Field(description="Against the other cars' real race times.")
    real_position: int | None
    estimated_gap_to_leader_s: float | None = Field(
        description="Estimated race time minus the fastest other finisher's real time "
        "(negative: ahead of all)."
    )
    fuel_s_per_lap: float = Field(description="Fuel and track effect per lap used by the model.")
    compounds: list[CompoundUsed]
    pit_loss: PitLossSummary
    notes: list[str] = Field(description="Assumptions and warnings to repeat when quoting the result.")


class SqlAnswer(Output):
    """The answer to a free-form question, from one generated, checked, read-only SQL query."""

    question: str
    sql: str = Field(description="The query that produced the rows; show it when asked how.")
    columns: list[str]
    rows: list[list[str | int | float | bool | None]] = Field(description="The rows, in the query's order.")
    row_count: int
    truncated: bool = Field(description="True when there were more rows than returned.")
    backend: str = Field(description='Which model wrote the query: "finetuned" (local) or "groq".')
    notes: list[str] = Field(description="Repeat these when you quote the answer.")
