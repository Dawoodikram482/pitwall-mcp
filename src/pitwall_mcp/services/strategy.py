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
from pitwall_mcp.services.f1_data import F1Data
from pitwall_mcp.strategy import model as lap_model
from pitwall_mcp.strategy import pitloss
from pitwall_mcp.strategy.backtest import load_priors
from pitwall_mcp.strategy.data import RaceData
from pitwall_mcp.strategy.model import CompoundPriors, LapTimeModel, ModelError
from pitwall_mcp.strategy.pitloss import PitLoss
from pitwall_mcp.strategy.simulate import Comparison, StintPlan, compare

CACHE_SIZE = 32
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
