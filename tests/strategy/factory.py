"""Synthetic races with known parameters, so tests can check what the model recovers."""

from dataclasses import dataclass, field, replace

import numpy as np

from pitwall_mcp.strategy.data import Finisher, Lap, Neutralisation, RaceData, Stint

TRUTH_OFFSET = {"SOFT": -0.6, "MEDIUM": 0.0, "HARD": 0.4}
TRUTH_DEGRADATION = {"SOFT": 0.09, "MEDIUM": 0.05, "HARD": 0.03}
TRUTH_FUEL = -0.05
TRUTH_PIT_LOSS = 22.0
TRUTH_VSC_PIT_LOSS = 12.0
VSC_LAP_TIME = 120.0


@dataclass
class Spec:
    """One driver: pace and stints as (compound, laps, starting tyre age)."""

    number: int
    code: str
    pace: float
    stints: list[tuple[str, int, int]]
    status: str = "finished"


@dataclass
class RaceSpec:
    drivers: list[Spec]
    total_laps: int = 50
    noise: float = 0.05
    vsc: tuple[int, int] | None = None
    red_flag_lap: int | None = None
    seed: int = 7
    extra_laps: list[Lap] = field(default_factory=list)


def default_drivers(n: int = 12, total_laps: int = 50) -> list[Spec]:
    """A field where strategies vary: one-stops and two-stops on every compound."""
    plans = [
        [("MEDIUM", 20, 0), ("HARD", 30, 0)],
        [("SOFT", 14, 2), ("HARD", 36, 0)],
        [("MEDIUM", 25, 0), ("SOFT", 25, 0)],
        [("SOFT", 12, 2), ("MEDIUM", 18, 0), ("SOFT", 20, 0)],
        [("HARD", 28, 0), ("MEDIUM", 22, 0)],
        [("MEDIUM", 18, 0), ("MEDIUM", 32, 0)],
    ]
    drivers = []
    for i in range(n):
        plan = plans[i % len(plans)]
        scale = total_laps / 50
        stints = [(c, round(laps * scale), age) for c, laps, age in plan]
        stints[-1] = (stints[-1][0], total_laps - sum(s[1] for s in stints[:-1]), stints[-1][2])
        drivers.append(Spec(number=i + 1, code=f"D{i + 1:02d}", pace=90.0 + 0.15 * i, stints=stints))
    return drivers


def build(spec: RaceSpec) -> RaceData:
    """Lap times from the model's own formula plus noise; real-looking pit and VSC laps."""
    rng = np.random.default_rng(spec.seed)
    laps: list[Lap] = []
    stints: list[Stint] = []
    gaps: dict[int, float] = {}
    for driver in spec.drivers:
        lap_number, elapsed = 1, 0.0
        for number, (compound, length, start_age) in enumerate(driver.stints, 1):
            stints.append(
                Stint(driver.number, number, compound, lap_number, lap_number + length - 1, start_age)
            )
            for i in range(length):
                age = start_age + i
                time = (
                    driver.pace
                    + TRUTH_OFFSET[compound]
                    + TRUTH_DEGRADATION[compound] * age
                    + TRUTH_FUEL * lap_number
                    + float(rng.normal(0, spec.noise))
                )
                if lap_number == 1:
                    time += 5.0
                vsc = spec.vsc is not None and spec.vsc[0] <= lap_number <= spec.vsc[1]
                if vsc:
                    time = VSC_LAP_TIME + float(rng.normal(0, spec.noise))
                if spec.red_flag_lap == lap_number:
                    time += 1500.0
                pit_in = i == length - 1 and number < len(driver.stints)
                pit_out = i == 0 and number > 1
                if pit_in or pit_out:
                    in_lap = lap_number if pit_in else lap_number - 1
                    # Like the model: a stop counts as neutralised when its in-lap or out-lap is.
                    stop_in_vsc = spec.vsc is not None and (
                        spec.vsc[0] <= in_lap <= spec.vsc[1] or spec.vsc[0] <= in_lap + 1 <= spec.vsc[1]
                    )
                    loss = TRUTH_VSC_PIT_LOSS if stop_in_vsc else TRUTH_PIT_LOSS
                    if spec.red_flag_lap in (lap_number, lap_number + 1, lap_number - 1):
                        loss = 0.0
                    time += loss / 2
                elapsed += time
                gaps.setdefault(lap_number, 0.0)
                laps.append(
                    Lap(
                        driver=driver.number,
                        lap=lap_number,
                        time_s=round(time, 3),
                        compound=compound,
                        tyre_age=age,
                        stint=number,
                        pit_in=pit_in,
                        pit_out=pit_out,
                        gap_to_leader_s=elapsed,
                    )
                )
                lap_number += 1
    # gap_to_leader relative to the fastest cumulative time on each lap
    by_lap: dict[int, float] = {}
    for lap in laps:
        by_lap[lap.lap] = min(by_lap.get(lap.lap, float("inf")), lap.gap_to_leader_s or 0.0)
    laps = [
        replace(lap, gap_to_leader_s=round((lap.gap_to_leader_s or 0.0) - by_lap[lap.lap], 3)) for lap in laps
    ] + spec.extra_laps
    totals = {d.number: sum(lap.time_s or 0 for lap in laps if lap.driver == d.number) for d in spec.drivers}
    order = sorted(spec.drivers, key=lambda d: totals[d.number])
    finishers = tuple(
        Finisher(
            driver=d.number, code=d.code, position=i + 1, grid=d.number, laps=spec.total_laps, status=d.status
        )
        for i, d in enumerate(order)
    )
    neutralisations = (Neutralisation("VSC", spec.vsc[0], spec.vsc[1]),) if spec.vsc else ()
    return RaceData(
        session_key=spec.seed,
        year=2026,
        event="Test Grand Prix",
        circuit="Test",
        circuit_key=99,
        total_laps=spec.total_laps,
        laps=tuple(laps),
        stints=tuple(stints),
        neutralisations=neutralisations,
        finishers=finishers,
    )


def race(**kwargs: object) -> RaceData:
    """A default synthetic race; keyword arguments override ``RaceSpec`` fields."""
    total = int(kwargs.get("total_laps", 50))  # type: ignore[call-overload]
    spec = RaceSpec(drivers=default_drivers(total_laps=total), **kwargs)  # type: ignore[arg-type]
    return build(spec)
