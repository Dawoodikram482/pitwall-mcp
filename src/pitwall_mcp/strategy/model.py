"""A lap-time model per race, fitted with robust least squares.

For a clean green-flag lap of driver ``d`` on compound ``c`` with tyre age ``a`` on lap ``n``:

    lap_time = pace[d] + offset[c] + degradation[c] * a + fuel * n

- ``pace[d]``: the driver's (and car's) lap time on a new medium at the start, with the
  fuel term at lap 0. One value per driver absorbs car and driver differences.
- ``offset[c]``: how much faster or slower compound ``c`` is than the medium when new.
- ``degradation[c]``: seconds lost per lap of tyre age on that compound (linear).
- ``fuel``: seconds gained per lap as fuel burns off and the track rubbers in (negative).

Tyre age and lap number rise together within a stint, so ``fuel`` is identified by comparing
stints that start at different points of the race. A compound is only estimated from a race
when that race has enough of it (``MIN_STINTS`` stints, ``MIN_LAPS`` clean laps); otherwise its
parameters come from ``CompoundPriors`` (the same circuit in other years, then all races).

What the model deliberately ignores, and why each is acceptable for strategy questions, is
listed in ADR 6: traffic and dirty air, track position, non-linear tyre cliffs, temperature
changes during the race, and driver management of pace.
"""

from dataclasses import dataclass, field
from statistics import median

import numpy as np

from pitwall_mcp.strategy.data import DRY_COMPOUNDS, Lap, RaceData

REFERENCE = "MEDIUM"
MIN_STINTS = 3
MIN_LAPS = 40
MIN_DRIVER_LAPS = 8
SLOW_LAP_FACTOR = 1.10
"""Laps slower than this multiple of the driver's median clean lap are incidents, not pace."""
TRIM_SIGMAS = 3.0
TRIM_ROUNDS = 5
FUEL_RANGE = (-0.12, 0.0)
"""Plausible fuel-and-track effect per lap. Outside it, the race's estimate is not trusted."""
OFFSET_RANGE = (-2.0, 2.0)
DEGRADATION_RANGE = (-0.03, 0.30)
"""Plausible compound offset vs the medium and degradation per lap (slightly negative is
track evolution beating wear; it is clamped to 0). Outside them a compound is refitted from
priors instead of the race."""


class ModelError(ValueError):
    """The race cannot be modelled (wet, too little data). The message says why."""


@dataclass(frozen=True)
class CompoundParams:
    """A compound's offset to the medium and degradation, and where they came from."""

    compound: str
    offset_s: float
    degradation_s_per_lap: float
    clean_laps: int
    stints: int
    source: str  # "race" or where the prior came from
    max_tyre_age: int | None = None
    raw_degradation_s_per_lap: float = 0.0
    """The fitted value before clamping at 0."""


@dataclass(frozen=True)
class CompoundPriors:
    """Compound parameters to use where a race has too little data, with where they came from."""

    params: dict[str, tuple[float, float]]  # compound -> (offset vs medium, degradation)
    fuel_s_per_lap: float | None
    source: str

    @staticmethod
    def from_models(models: list["LapTimeModel"], source: str) -> "CompoundPriors":
        """Medians over races where each compound (and the medium, for offsets) was fitted."""
        params: dict[str, tuple[float, float]] = {}
        for compound in DRY_COMPOUNDS:
            fitted = [m.compounds[compound] for m in models if m.fitted(compound) and m.fitted(REFERENCE)]
            if fitted:
                params[compound] = (
                    median(p.offset_s for p in fitted),
                    median(p.degradation_s_per_lap for p in fitted),
                )
        fuels = [m.fuel_s_per_lap for m in models if m.fuel_source == "race"]
        return CompoundPriors(params=params, fuel_s_per_lap=median(fuels) if fuels else None, source=source)

    def merged_with(self, fallback: "CompoundPriors") -> "CompoundPriors":
        """These priors, with gaps filled from ``fallback``."""
        if not self.params and self.fuel_s_per_lap is None:
            return fallback
        params = {**fallback.params, **self.params}
        fuel = self.fuel_s_per_lap if self.fuel_s_per_lap is not None else fallback.fuel_s_per_lap
        return CompoundPriors(
            params=params, fuel_s_per_lap=fuel, source=f"{self.source}, then {fallback.source}"
        )


NO_PRIORS = CompoundPriors(params={}, fuel_s_per_lap=None, source="no priors")


@dataclass(frozen=True)
class LapTimeModel:
    """The fitted model of one race."""

    session_key: int
    pace_s: dict[int, float]
    compounds: dict[str, CompoundParams]
    fuel_s_per_lap: float
    fuel_source: str
    residual_mae_s: float
    laps_used: int
    laps_trimmed: int
    driver_laps: dict[int, int] = field(default_factory=dict)

    def fitted(self, compound: str) -> bool:
        """True when the compound was estimated from this race, not from priors."""
        params = self.compounds.get(compound)
        return params is not None and params.source == "race"

    def lap_time(self, driver: int, compound: str, tyre_age: int, lap: int) -> float:
        """Predicted green-flag lap time."""
        if driver not in self.pace_s:
            raise ModelError(f"Driver {driver} has too few clean laps in this race to model their pace.")
        if compound not in self.compounds:
            raise ModelError(f"No parameters for {compound} in this race or its priors.")
        params = self.compounds[compound]
        return (
            self.pace_s[driver]
            + params.offset_s
            + params.degradation_s_per_lap * max(tyre_age, 0)
            + self.fuel_s_per_lap * lap
        )


def clean_laps(race: RaceData, exclude: frozenset[tuple[int, int]] = frozenset()) -> list[Lap]:
    """Green-flag racing laps on dry tyres: no lap 1, pit laps, neutralised or restart laps.

    ``exclude`` holds ``(driver, stint number)`` pairs to leave out (for held-out backtests).
    """
    laps = [
        lap
        for lap in race.laps
        if lap.time_s is not None
        and lap.lap > 1
        and not lap.pit_in
        and not lap.pit_out
        and lap.compound in DRY_COMPOUNDS
        and lap.tyre_age is not None
        and race.neutralised(lap.lap) is None
        and not race.restart_lap(lap.lap)
        and not race.slow_lap(lap.lap)
        and (lap.driver, lap.stint) not in exclude
    ]
    medians: dict[int, float] = {}
    for driver in {lap.driver for lap in laps}:
        medians[driver] = median(
            lap.time_s for lap in laps if lap.driver == driver and lap.time_s is not None
        )
    return [
        lap for lap in laps if lap.time_s is not None and lap.time_s <= SLOW_LAP_FACTOR * medians[lap.driver]
    ]


def fit(
    race: RaceData,
    priors: CompoundPriors = NO_PRIORS,
    exclude: frozenset[tuple[int, int]] = frozenset(),
) -> LapTimeModel:
    """Fit the lap-time model to one race. Raises ``ModelError`` when it cannot be modelled.

    A compound whose race estimate is implausible (``OFFSET_RANGE``, ``DEGRADATION_RANGE``) is
    dropped from the race fit and taken from the priors; the fit is then repeated.
    """
    dropped: set[str] = set()
    while True:
        model = _fit_once(race, priors, exclude, frozenset(dropped))
        implausible = {
            c
            for c, p in model.compounds.items()
            if p.source == "race"
            and (
                not OFFSET_RANGE[0] <= p.offset_s <= OFFSET_RANGE[1]
                or not DEGRADATION_RANGE[0] <= p.raw_degradation_s_per_lap <= DEGRADATION_RANGE[1]
            )
        }
        if not implausible:
            return model
        if REFERENCE in implausible or implausible >= {
            c for c, p in model.compounds.items() if p.source == "race"
        }:
            raise ModelError(
                f"The lap times of {race.year} {race.event} do not fit the model plausibly "
                f"({', '.join(sorted(implausible))}); it is left out rather than guessed."
            )
        dropped |= implausible


def _fit_once(
    race: RaceData,
    priors: CompoundPriors,
    exclude: frozenset[tuple[int, int]],
    dropped: frozenset[str],
) -> LapTimeModel:
    if race.wet_share() > 0.10:
        raise ModelError(
            f"{race.year} {race.event} was run on intermediates or wets for "
            f"{race.wet_share():.0%} of laps; the model covers dry running only."
        )
    laps = clean_laps(race, exclude)
    counts = {d: sum(lap.driver == d for lap in laps) for d in {lap.driver for lap in laps}}
    laps = [lap for lap in laps if counts[lap.driver] >= MIN_DRIVER_LAPS]

    usage = _usage(laps)
    supported = [
        c for c in DRY_COMPOUNDS if usage[c][0] >= MIN_STINTS and usage[c][1] >= MIN_LAPS and c not in dropped
    ]
    if not supported:
        raise ModelError("Too few clean laps on any dry compound to fit the model.")
    laps = [lap for lap in laps if lap.compound in supported]
    drivers = sorted({lap.driver for lap in laps})
    reference = REFERENCE if REFERENCE in supported else max(supported, key=lambda c: usage[c][1])

    fuel = None
    beta, keep = _fit_least_squares(laps, drivers, supported, reference, fixed_fuel=None)
    fuel = float(beta[-1])
    fuel_source = "race"
    if not FUEL_RANGE[0] <= fuel <= FUEL_RANGE[1] and priors.fuel_s_per_lap is not None:
        fuel, fuel_source = priors.fuel_s_per_lap, priors.source
        beta, keep = _fit_least_squares(laps, drivers, supported, reference, fixed_fuel=fuel)

    n_drivers = len(drivers)
    others = [c for c in supported if c != reference]
    pace = {d: float(beta[i]) for i, d in enumerate(drivers)}
    offsets = {reference: 0.0} | {c: float(beta[n_drivers + i]) for i, c in enumerate(others)}
    base = n_drivers + len(others)
    degradation = {c: float(beta[base + i]) for i, c in enumerate(supported)}

    # Express everything relative to a new medium, so pace means the same in every race.
    shift = 0.0
    if reference != REFERENCE:
        if reference not in priors.params:
            raise ModelError(f"No medium running and no prior to relate {reference} to the medium.")
        shift = priors.params[reference][0]  # reference's offset vs medium
    # The reference's laps carry its offset in the driver pace; move it to the compound.
    pace = {d: p - shift for d, p in pace.items()}
    offsets = {c: o + shift for c, o in offsets.items()}

    ages = {c: max((lap.tyre_age or 0) for lap in laps if lap.compound == c) for c in supported}
    compounds = {
        c: CompoundParams(
            compound=c,
            offset_s=offsets[c],
            degradation_s_per_lap=max(degradation[c], 0.0),
            clean_laps=usage[c][1],
            stints=usage[c][0],
            source="race",
            max_tyre_age=ages[c],
            raw_degradation_s_per_lap=degradation[c],
        )
        for c in supported
    }
    for c in DRY_COMPOUNDS:
        if c not in compounds and c in priors.params:
            offset, deg = priors.params[c]
            compounds[c] = CompoundParams(
                compound=c,
                offset_s=offset,
                degradation_s_per_lap=max(deg, 0.0),
                clean_laps=usage[c][1],
                stints=usage[c][0],
                source=priors.source,
                raw_degradation_s_per_lap=deg,
            )

    residuals = _residuals(laps, beta, drivers, supported, reference, fuel if fuel_source != "race" else None)
    return LapTimeModel(
        session_key=race.session_key,
        pace_s=pace,
        compounds=compounds,
        fuel_s_per_lap=fuel,
        fuel_source=fuel_source,
        residual_mae_s=float(np.mean(np.abs(residuals[keep]))),
        laps_used=int(keep.sum()),
        laps_trimmed=int((~keep).sum()),
        driver_laps={d: sum(lap.driver == d for lap in laps) for d in drivers},
    )


# --- internals -------------------------------------------------------------------------------


def _usage(laps: list[Lap]) -> dict[str, tuple[int, int]]:
    """Per compound: (number of stints, number of clean laps)."""
    return {
        c: (
            len({(lap.driver, lap.stint) for lap in laps if lap.compound == c}),
            sum(lap.compound == c for lap in laps),
        )
        for c in DRY_COMPOUNDS
    }


def _design(
    laps: list[Lap], drivers: list[int], compounds: list[str], reference: str, with_fuel: bool
) -> tuple[np.ndarray, np.ndarray]:
    others = [c for c in compounds if c != reference]
    column = {d: i for i, d in enumerate(drivers)}
    n = len(drivers) + len(others) + len(compounds) + (1 if with_fuel else 0)
    x = np.zeros((len(laps), n))
    y = np.empty(len(laps))
    for row, lap in enumerate(laps):
        x[row, column[lap.driver]] = 1.0
        if lap.compound in others:
            x[row, len(drivers) + others.index(lap.compound)] = 1.0
        x[row, len(drivers) + len(others) + compounds.index(lap.compound or "")] = float(lap.tyre_age or 0)
        if with_fuel:
            x[row, -1] = float(lap.lap)
        y[row] = lap.time_s or 0.0
    return x, y


def _fit_least_squares(
    laps: list[Lap], drivers: list[int], compounds: list[str], reference: str, fixed_fuel: float | None
) -> tuple[np.ndarray, np.ndarray]:
    """Least squares, refitted after trimming residuals beyond ``TRIM_SIGMAS`` robust sigmas."""
    x, y = _design(laps, drivers, compounds, reference, with_fuel=fixed_fuel is None)
    if fixed_fuel is not None:
        y = y - fixed_fuel * np.array([lap.lap for lap in laps], dtype=float)
    keep = np.ones(len(y), dtype=bool)
    beta = np.zeros(x.shape[1])
    for _ in range(TRIM_ROUNDS):
        beta, *_ = np.linalg.lstsq(x[keep], y[keep], rcond=None)
        residuals = y - x @ beta
        spread = 1.4826 * float(np.median(np.abs(residuals[keep] - np.median(residuals[keep]))))
        new_keep = np.abs(residuals) <= TRIM_SIGMAS * max(spread, 0.05)
        if np.array_equal(new_keep, keep):
            break
        keep = new_keep
    if fixed_fuel is not None:
        beta = np.append(beta, fixed_fuel)
    return beta, keep


def _residuals(
    laps: list[Lap],
    beta: np.ndarray,
    drivers: list[int],
    compounds: list[str],
    reference: str,
    fixed_fuel: float | None,
) -> np.ndarray:
    x, y = _design(laps, drivers, compounds, reference, with_fuel=True)
    residuals: np.ndarray = y - x @ beta
    return residuals
