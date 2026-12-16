"""Deterministic race simulation for one driver and a stint plan.

The race is replayed lap by lap:

- **Lap 1** takes the driver's real lap 1 time: starts are not modelled and are the same for
  every plan.
- **Green laps** come from the race's ``LapTimeModel`` for the planned compound and tyre age.
- **Neutralised and slow laps** (SC, VSC, damp) take the driver's real time on that lap. If
  they pitted on it in reality, the plan takes the time of the nearest car on track that did
  not: under a VSC, lap times depend on where a car is when it starts and ends.
- **Each stop** adds the race's measured pit loss for the condition of its in-lap. A tyre
  change during a red flag costs nothing (teams may change tyres while the race is stopped),
  and a lap that includes the stoppage keeps its real time.

Comparing two plans for the same driver cancels most of the model's bias, because both share
the driver's pace, the start and the neutralisations. ``compare`` reports that difference,
then applies it to the driver's real race time to estimate where they would have finished
against the other cars' real times. That ignores traffic and track position, which the
result says in its notes.
"""

from dataclasses import dataclass, field

from pitwall_mcp.strategy.data import DRY_COMPOUNDS, RaceData
from pitwall_mcp.strategy.model import LapTimeModel, ModelError
from pitwall_mcp.strategy.pitloss import PitLoss

MAX_STINTS = 5
EXTRAPOLATION_MARGIN = 3
"""Tyre ages this far beyond the oldest set seen in the race are flagged as extrapolated."""


@dataclass(frozen=True)
class StintPlan:
    """One stint of a plan: compound, number of laps and starting tyre age."""

    compound: str
    laps: int
    tyre_age_at_start: int | None = None
    """None: a new set (age 0), except the first stint, which keeps the real starting set's
    age when the compound matches."""


@dataclass(frozen=True)
class SimulatedStint:
    """A simulated stint and its total time."""

    compound: str
    lap_start: int
    lap_end: int
    tyre_age_at_start: int
    time_s: float


@dataclass(frozen=True)
class SimulatedStop:
    """A simulated stop and what it cost."""

    lap: int
    condition: str
    loss_s: float


@dataclass(frozen=True)
class Simulation:
    """A simulated race for one driver."""

    driver: int
    total_s: float
    stints: tuple[SimulatedStint, ...]
    stops: tuple[SimulatedStop, ...]
    lap_times_s: tuple[float, ...]
    notes: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class Comparison:
    """A plan against what the driver really did."""

    driver: int
    actual: Simulation
    alternative: Simulation
    delta_s: float
    """alternative - actual; negative means the alternative is faster."""
    real_race_time_s: float | None
    model_error_s: float | None
    """Simulated actual plan minus the real race time: how well the model replays this race."""
    estimated_race_time_s: float | None
    estimated_position: int | None
    real_position: int | None
    notes: tuple[str, ...]


def actual_plan(race: RaceData, driver: int) -> list[StintPlan]:
    """The stints the driver really ran, as a plan.

    Stint boundaries in the timing data are sometimes one lap off the pit-in flag; the stops
    are aligned to the real pit-in laps so a replay stops where the driver did.
    """
    stints = race.driver_stints(driver)
    if not stints:
        raise ModelError(f"No stints for {race.code(driver)} in this race.")
    expected = 1
    for stint in stints:
        if stint.lap_start != expected:
            raise ModelError(f"The stint data for {race.code(driver)} has a gap at lap {expected}.")
        expected = stint.lap_end + 1
    ends = [s.lap_end for s in stints]
    for i in range(len(ends) - 1):
        for candidate in (ends[i], ends[i] + 1, ends[i] - 1):
            real = race.lap(driver, candidate)
            if real is not None and real.pit_in:
                ends[i] = candidate
                break
    starts = [1] + [end + 1 for end in ends[:-1]]
    return [
        StintPlan(
            compound=s.compound or "UNKNOWN", laps=end - start + 1, tyre_age_at_start=s.tyre_age_at_start or 0
        )
        for s, start, end in zip(stints, starts, ends, strict=True)
    ]


def simulate(
    race: RaceData, model: LapTimeModel, pit_loss: PitLoss, driver: int, plan: list[StintPlan]
) -> Simulation:
    """Simulate ``driver``'s race on ``plan``; raises ``ModelError`` for an invalid plan."""
    _validate(race, model, driver, plan)
    notes: list[str] = []
    planned_in_laps = set()
    running = 0
    for stint in plan[:-1]:
        running += stint.laps
        planned_in_laps.add(running)
    real_stops = {
        lap.lap
        for lap in race.driver_laps(driver)
        if lap.pit_in
        and lap.lap in planned_in_laps
        and (race.neutralised(lap.lap) or race.neutralised(lap.lap + 1) or race.slow_lap(lap.lap))
    }
    real_first = race.driver_stints(driver)[:1]
    times: list[float] = []
    stints: list[SimulatedStint] = []
    stops: list[SimulatedStop] = []
    lap = 1
    for index, stint in enumerate(plan):
        if stint.tyre_age_at_start is not None:
            start_age = stint.tyre_age_at_start
        elif index == 0 and real_first and real_first[0].compound == stint.compound:
            start_age = real_first[0].tyre_age_at_start or 0
        else:
            start_age = 0
        params = model.compounds[stint.compound]
        if params.source != "race":
            notes.append(
                f"{stint.compound} parameters come from {params.source}: this race had too little of it."
            )
        oldest = start_age + stint.laps - 1
        if params.max_tyre_age is not None and oldest > params.max_tyre_age + EXTRAPOLATION_MARGIN:
            notes.append(
                f"A {stint.laps}-lap {stint.compound.lower()} stint reaches tyre age {oldest}; the oldest "
                f"{stint.compound.lower()} in this race was {params.max_tyre_age} laps, so its pace is "
                "extrapolated."
            )
        stint_time = 0.0
        first = lap
        for age in range(start_age, start_age + stint.laps):
            time = _lap_time(race, model, driver, stint.compound, age, lap, real_stops)
            times.append(time)
            stint_time += time
            lap += 1
        stints.append(
            SimulatedStint(
                compound=stint.compound,
                lap_start=first,
                lap_end=lap - 1,
                tyre_age_at_start=start_age,
                time_s=stint_time,
            )
        )
        if index < len(plan) - 1:
            in_lap = lap - 1
            if any(race.suspended(driver, n) or race.red_flag_stop(driver, n) for n in (in_lap, in_lap + 1)):
                stops.append(SimulatedStop(lap=in_lap, condition="red flag", loss_s=0.0))
                continue
            condition = race.neutralised(in_lap) or race.neutralised(in_lap + 1) or "green"
            if in_lap in real_stops:
                # The driver really stopped on this lap under a neutralisation: the real in-lap
                # and out-lap already contain the stop.
                stops.append(SimulatedStop(lap=in_lap, condition=f"{condition}, as in the race", loss_s=0.0))
                continue
            loss = pit_loss.for_condition(condition)
            if loss is None:
                raise ModelError("No pit loss is known for this race or circuit.")
            stops.append(SimulatedStop(lap=in_lap, condition=condition, loss_s=loss))
    if len({s.compound for s in plan}) < 2:
        notes.append("The plan uses one compound; a dry race requires at least two.")
    total = sum(times) + sum(s.loss_s for s in stops)
    return Simulation(
        driver=driver,
        total_s=round(total, 3),
        stints=tuple(stints),
        stops=tuple(stops),
        lap_times_s=tuple(round(t, 3) for t in times),
        notes=tuple(dict.fromkeys(notes)),
    )


def compare(
    race: RaceData, model: LapTimeModel, pit_loss: PitLoss, driver: int, plan: list[StintPlan]
) -> Comparison:
    """The plan against what the driver really did, and where it would have put them."""
    actual = simulate(race, model, pit_loss, driver, actual_plan(race, driver))
    alternative = simulate(race, model, pit_loss, driver, plan)
    delta = round(alternative.total_s - actual.total_s, 3)
    real = race.race_time(driver)
    notes = list(alternative.notes)
    estimated_time = estimated_position = None
    if real is not None:
        estimated_time = round(real + delta, 3)
        others = [
            t for f in race.finishers if f.driver != driver and (t := race.race_time(f.driver)) is not None
        ]
        estimated_position = 1 + sum(t < estimated_time for t in others)
        notes.append(
            "The position assumes the other cars' races stay as they were: traffic, track position "
            "and their reactions to this strategy are not modelled."
        )
    else:
        notes.append("The driver did not complete the race distance, so no finishing position is estimated.")
    finisher = race.finisher(driver)
    return Comparison(
        driver=driver,
        actual=actual,
        alternative=alternative,
        delta_s=delta,
        real_race_time_s=round(real, 3) if real is not None else None,
        model_error_s=round(actual.total_s - real, 3) if real is not None else None,
        estimated_race_time_s=estimated_time,
        estimated_position=estimated_position,
        real_position=finisher.position if finisher else None,
        notes=tuple(dict.fromkeys(notes)),
    )


# --- internals -------------------------------------------------------------------------------


def _validate(race: RaceData, model: LapTimeModel, driver: int, plan: list[StintPlan]) -> None:
    if not plan:
        raise ModelError("The plan needs at least one stint.")
    if len(plan) > MAX_STINTS:
        raise ModelError(f"At most {MAX_STINTS} stints are simulated.")
    for stint in plan:
        if stint.compound not in DRY_COMPOUNDS:
            raise ModelError(
                f"Compound {stint.compound} is not modelled; use one of {', '.join(DRY_COMPOUNDS)}."
            )
        if stint.compound not in model.compounds:
            raise ModelError(f"No {stint.compound} parameters for this race or its priors.")
        if stint.laps < 1:
            raise ModelError("Every stint needs at least one lap.")
    total = sum(s.laps for s in plan)
    if total != race.total_laps:
        raise ModelError(f"The stints add up to {total} laps; the race was {race.total_laps} laps.")
    if driver not in model.pace_s:
        raise ModelError(f"{race.code(driver)} has too few clean laps in this race to model their pace.")


def _lap_time(
    race: RaceData, model: LapTimeModel, driver: int, compound: str, age: int, lap: int, real_stops: set[int]
) -> float:
    real = race.lap(driver, lap)
    if (lap in real_stops or lap - 1 in real_stops) and real is not None and real.time_s is not None:
        return real.time_s
    if (
        (race.suspended(driver, lap) or race.red_flag_stop(driver, lap))
        and real is not None
        and real.time_s is not None
    ):
        return real.time_s
    if lap == 1 or race.neutralised(lap) or race.slow_lap(lap):
        if real is not None and real.time_s is not None and not (real.pit_in or real.pit_out):
            return real.time_s
        nearby = race.nearby_lap_time(driver, lap)
        if nearby is not None:
            return nearby
    return model.lap_time(driver, compound, age, lap)
