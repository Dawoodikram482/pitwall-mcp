"""The strategy model as a service: fitted races, priors and pit losses, cached.

Fitting a race takes milliseconds; loading it from Postgres takes longer, so races, fitted
models and pit losses are cached per session (finished races never change). Gaps in a race's
own data are filled in this order:

1. the race itself;
2. the same circuit in other seasons (compound parameters and pit loss);
3. the priors shipped with the package (``strategy/priors.json``, written by the backtest).

Every result says where its numbers came from, so the agent can say it too.
"""

from collections.abc import Callable

from pitwall_mcp.domain.errors import InvalidRequestError, NoDataError
from pitwall_mcp.domain.models import (
    CompoundUsed,
    PitLossResult,
    PitLossSummary,
    PlanResult,
    SimulatedStintInfo,
    SimulatedStopInfo,
    StintInput,
    StopLossInfo,
    StrategySimulation,
)
from pitwall_mcp.services.f1_data import F1Data
from pitwall_mcp.strategy import model as lap_model
from pitwall_mcp.strategy import pitloss
from pitwall_mcp.strategy.backtest import load_priors
from pitwall_mcp.strategy.data import RaceData
from pitwall_mcp.strategy.model import CompoundPriors, LapTimeModel, ModelError
from pitwall_mcp.strategy.pitloss import PitLoss
from pitwall_mcp.strategy.simulate import Comparison, Simulation, StintPlan, compare

CACHE_SIZE = 32
MAX_STOPS_LISTED = 40
"""Races kept per cache; finished races never change, so entries never go stale."""
NO_HISTORY = PitLoss(None, None, None, (), "no other races at this circuit")


def _cached[K, V](cache: dict[K, V], key: K, make: Callable[[], V]) -> V:
    """A small bounded cache: the oldest entry goes when it is full."""
    if key not in cache:
        if len(cache) >= CACHE_SIZE:
            cache.pop(next(iter(cache)))
        cache[key] = make()
    return cache[key]


class Strategy:
    """Fitted models, pit losses and simulations for loaded races, with caching."""

    def __init__(
        self, f1: F1Data, priors: CompoundPriors | None = None, pit_loss: PitLoss | None = None
    ) -> None:
        packaged_priors, packaged_loss = load_priors()
        self._f1 = f1
        self._priors = priors or packaged_priors
        self._fallback_loss = pit_loss or packaged_loss
        self._races: dict[int, RaceData] = {}
        self._models: dict[int, LapTimeModel] = {}
        self._losses: dict[int, PitLoss] = {}
        self._circuits: dict[tuple[int, int], tuple[CompoundPriors, PitLoss]] = {}

    # --- public -----------------------------------------------------------------------------

    def race(self, session_key: int) -> RaceData:
        """The race as the strategy model sees it."""
        return _cached(self._races, session_key, lambda: self._f1.race_data(session_key))

    def model(self, session_key: int) -> LapTimeModel:
        """The race's fitted lap-time model, with circuit and packaged priors for gaps."""
        return _cached(self._models, session_key, lambda: self._fit(session_key))

    def pit_loss(self, session_key: int) -> PitLoss:
        """Pit loss per condition: the race, then the circuit's other races, then the priors."""
        return _cached(self._losses, session_key, lambda: self._measure(session_key))

    def simulate(self, session_key: int, driver: str, plan: list[StintPlan]) -> Comparison:
        """Compare ``plan`` with what ``driver`` (number or code) really did in the race."""
        race = self.race(session_key)
        number = self._driver_number(race, driver)
        try:
            return compare(race, self.model(session_key), self.pit_loss(session_key), number, plan)
        except ModelError as exc:
            raise InvalidRequestError(str(exc)) from exc

    # --- tool outputs ----------------------------------------------------------------------

    def pit_loss_result(self, session_key: int) -> PitLossResult:
        """The ``pit_loss`` tool: measured, used and historical pit loss for a race."""
        session = self._f1.session(session_key)
        race = self.race(session_key)
        measured = pitloss.race_pit_loss(race)
        _, history = self._circuit(race, session_key)
        used = self.pit_loss(session_key)
        counts = {c: sum(s.condition == c for s in measured.stops) for c in pitloss.CONDITIONS}
        notes = [
            "Loss is measured over the in-lap and out-lap against not stopping, so it includes the slower "
            "pit entry and the cold-tyre out-lap, not only the pit lane.",
        ]
        origins = self._origins(session_key)
        for condition, minimum in pitloss.MIN_STOPS.items():
            if counts[condition] < minimum and condition in origins and origins[condition] != "this race":
                notes.append(
                    f"Only {counts[condition]} {condition} stop(s) measured in this race; the {condition} "
                    f"figure used comes from {origins[condition]}."
                )
        stops = sorted(measured.stops, key=lambda s: s.loss_s)[:MAX_STOPS_LISTED]
        return PitLossResult(
            session=session,
            measured=_summary(measured),
            used=_summary(used, source=_describe(origins)),
            circuit_history=_summary(history) if history.green_s or history.vsc_s or history.sc_s else None,
            stops_measured=counts,
            stops=[
                StopLossInfo(driver=race.code(s.driver), lap=s.lap, condition=s.condition, loss_s=s.loss_s)
                for s in stops
            ],
            notes=notes,
        )

    def simulation(self, session_key: int, driver: str, stints: list[StintInput]) -> StrategySimulation:
        """The ``simulate_strategy`` tool."""
        session = self._f1.session(session_key)
        plan = [StintPlan(s.compound, s.laps, s.tyre_age_at_start) for s in stints]
        result = self.simulate(session_key, driver, plan)
        race = self.race(session_key)
        fitted = self.model(session_key)
        code = race.code(result.driver)
        others = [
            t
            for f in race.finishers
            if f.driver != result.driver and (t := race.race_time(f.driver)) is not None
        ]
        gap = (
            round(result.estimated_race_time_s - min(others), 3)
            if result.estimated_race_time_s is not None and others
            else None
        )
        compounds = sorted({s.compound for s in plan} | {s.compound for s in result.actual.stints})
        loss = self.pit_loss(session_key)
        return StrategySimulation(
            session=session,
            driver=code,
            alternative=_plan(result.alternative),
            actual=_plan(result.actual),
            delta_s=result.delta_s,
            verdict=_verdict(code, result),
            real_race_time_s=result.real_race_time_s,
            model_error_s=result.model_error_s,
            estimated_race_time_s=result.estimated_race_time_s,
            estimated_position=result.estimated_position,
            real_position=result.real_position,
            estimated_gap_to_leader_s=gap,
            fuel_s_per_lap=round(fitted.fuel_s_per_lap, 4),
            compounds=[
                CompoundUsed(
                    compound=c,
                    offset_s=round(fitted.compounds[c].offset_s, 3),
                    degradation_s_per_lap=round(fitted.compounds[c].degradation_s_per_lap, 4),
                    source=fitted.compounds[c].source,
                )
                for c in compounds
                if c in fitted.compounds
            ],
            pit_loss=_summary(loss, source=_describe(self._origins(session_key))),
            notes=list(result.notes),
        )

    def _origins(self, session_key: int) -> dict[str, str]:
        """Where each condition's pit loss used by the simulation comes from."""
        race = self.race(session_key)
        layers = [
            (pitloss.race_pit_loss(race), "this race"),
            (self._circuit(race, session_key)[1], None),
            (self._fallback_loss, None),
        ]
        origins = {}
        for condition in pitloss.CONDITIONS:
            for loss, name in layers:
                if getattr(loss, _attr(condition)) is not None:
                    origins[condition] = name or loss.source
                    break
            else:
                if self.pit_loss(session_key).for_condition(condition) is not None:
                    origins[condition] = "a share of the green-flag loss"
        return origins

    # --- internals ---------------------------------------------------------------------------

    def _fit(self, session_key: int) -> LapTimeModel:
        race = self.race(session_key)
        circuit_priors, _ = self._circuit(race, session_key)
        try:
            return lap_model.fit(race, circuit_priors.merged_with(self._priors))
        except ModelError as exc:
            raise NoDataError(str(exc)) from exc

    def _measure(self, session_key: int) -> PitLoss:
        race = self.race(session_key)
        _, circuit_loss = self._circuit(race, session_key)
        return pitloss.race_pit_loss(race).merged_with(circuit_loss.merged_with(self._fallback_loss))

    def _circuit(self, race: RaceData, session_key: int) -> tuple[CompoundPriors, PitLoss]:
        if race.circuit_key is None:
            return lap_model.NO_PRIORS, NO_HISTORY
        key = (race.circuit_key, session_key)
        return _cached(self._circuits, key, lambda: self._circuit_history(race.circuit_key or 0, session_key))

    def _circuit_history(self, circuit_key: int, session_key: int) -> tuple[CompoundPriors, PitLoss]:
        """Priors and pit loss from the circuit's other races (not ``session_key`` itself)."""
        others = [s for s in self._f1.races_at_circuit(circuit_key) if s.session_key != session_key]
        if not others:
            return lap_model.NO_PRIORS, NO_HISTORY
        races = [self.race(s.session_key) for s in others]
        fits = []
        for race in races:
            try:
                fits.append(lap_model.fit(race, self._priors))
            except ModelError:
                continue
        years = ", ".join(str(r.year) for r in races)
        priors = CompoundPriors.from_models(fits, source=f"this circuit in {years}")
        stops = [s for race in races for s in pitloss.measure(race)]
        return priors, pitloss.summarise(stops, source=f"this circuit in {years}")

    @staticmethod
    def _driver_number(race: RaceData, driver: str) -> int:
        wanted = driver.strip().upper()
        for finisher in race.finishers:
            if wanted in (finisher.code.upper(), str(finisher.driver)):
                return finisher.driver
        codes = ", ".join(f"{f.code} ({f.driver})" for f in sorted(race.finishers, key=lambda f: f.driver))
        raise InvalidRequestError(f"No driver '{driver}' in session {race.session_key}. Drivers: {codes}.")


# --- conversions ---------------------------------------------------------------------------------


def _attr(condition: str) -> str:
    return {"green": "green_s", "VSC": "vsc_s", "SC": "sc_s"}[condition]


def _summary(loss: PitLoss, source: str | None = None) -> PitLossSummary:
    return PitLossSummary(
        green_s=loss.green_s, vsc_s=loss.vsc_s, sc_s=loss.sc_s, source=source or loss.source
    )


def _describe(origins: dict[str, str]) -> str:
    """Group conditions by source, e.g. "green, VSC from this race; SC from <priors>"."""
    by_source: dict[str, list[str]] = {}
    for condition, source in origins.items():
        by_source.setdefault(source, []).append(condition)
    return "; ".join(f"{', '.join(conditions)} from {source}" for source, conditions in by_source.items())


def _plan(simulation: Simulation) -> PlanResult:
    return PlanResult(
        stints=[
            SimulatedStintInfo(
                compound=s.compound,
                lap_start=s.lap_start,
                lap_end=s.lap_end,
                laps=s.lap_end - s.lap_start + 1,
                tyre_age_at_start=s.tyre_age_at_start,
                time_s=round(s.time_s, 3),
            )
            for s in simulation.stints
        ],
        stops=[
            SimulatedStopInfo(lap=s.lap, condition=s.condition, loss_s=s.loss_s) for s in simulation.stops
        ],
        total_s=simulation.total_s,
        strategy=", ".join(f"{s.compound} {s.lap_start}-{s.lap_end}" for s in simulation.stints),
    )


def _verdict(code: str, result: Comparison) -> str:
    speed = "faster" if result.delta_s < 0 else "slower"
    sentence = f"The plan is {abs(result.delta_s):.1f} s {speed} than what {code} really did"
    if result.estimated_position is not None and result.real_position is not None:
        if result.estimated_position == result.real_position:
            sentence += f", which would still have finished P{result.real_position}"
        else:
            sentence += (
                f", which would have finished about P{result.estimated_position} "
                f"instead of P{result.real_position}"
            )
    return sentence + "."
