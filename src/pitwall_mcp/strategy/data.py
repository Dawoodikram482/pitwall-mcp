"""A race as the strategy model sees it: laps, stints, neutralisations and results.

Plain frozen dataclasses with no database or numpy types, so models, the simulator and the
backtest can be tested with hand-built races.
"""

from dataclasses import dataclass, field
from statistics import median

DRY_COMPOUNDS = ("SOFT", "MEDIUM", "HARD")
WET_COMPOUNDS = ("INTERMEDIATE", "WET")
SUSPENDED_FACTOR = 3.0
"""A lap this many times longer than the field's usual lap includes a red-flag stoppage."""
SLOW_FIELD_FACTOR = 1.07
"""A lap where the field's median time is this much slower than usual was not racing pace:
a damp track, an unflagged incident, or a neutralisation the timing data missed."""


@dataclass(frozen=True)
class Lap:
    """One driver's lap as timed, with the tyre it was run on."""

    driver: int
    lap: int
    time_s: float | None
    compound: str | None
    tyre_age: int | None
    stint: int | None
    pit_in: bool = False
    pit_out: bool = False
    gap_to_leader_s: float | None = None
    """At the end of the lap; None for the leader's own lap data gaps or lapped cars."""


@dataclass(frozen=True)
class Stint:
    """A run on one set of tyres."""

    driver: int
    number: int
    compound: str | None
    lap_start: int
    lap_end: int
    tyre_age_at_start: int | None

    @property
    def laps(self) -> int:
        """Number of laps in the stint."""
        return self.lap_end - self.lap_start + 1


@dataclass(frozen=True)
class Neutralisation:
    """A safety car or virtual safety car period."""

    kind: str  # "SC" or "VSC"
    start_lap: int
    end_lap: int | None  # None: until the end of the race


@dataclass(frozen=True)
class Finisher:
    """A driver's classification in the race."""

    driver: int
    code: str
    position: int | None
    grid: int | None
    laps: int | None
    status: str  # finished, lapped, DNF, DNS, DSQ


@dataclass(frozen=True)
class RaceData:
    """One race: every lap, stint, neutralisation and result, with lookups."""

    session_key: int
    year: int
    event: str
    circuit: str | None
    circuit_key: int | None
    total_laps: int
    laps: tuple[Lap, ...]
    stints: tuple[Stint, ...]
    neutralisations: tuple[Neutralisation, ...]
    finishers: tuple[Finisher, ...]
    _by_driver: dict[int, dict[int, Lap]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _slow: frozenset[int] = field(default=frozenset(), init=False, repr=False, compare=False)
    _typical: float | None = field(default=None, init=False, repr=False, compare=False)
    _periods: tuple[tuple[str, int, int], ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        by_driver: dict[int, dict[int, Lap]] = {}
        for lap in self.laps:
            by_driver.setdefault(lap.driver, {})[lap.lap] = lap
        object.__setattr__(self, "_by_driver", by_driver)
        object.__setattr__(self, "_typical", None)
        field_times = {
            n: t for n in range(2, self.total_laps + 1) if (t := self.field_lap_time(n)) is not None
        }
        typical = median(field_times.values()) if field_times else None
        object.__setattr__(self, "_typical", typical)
        field_times = {
            n: t for n in range(2, self.total_laps + 1) if (t := self.field_lap_time(n)) is not None
        }
        slow = frozenset(
            n for n, t in field_times.items() if typical is not None and t > SLOW_FIELD_FACTOR * typical
        )
        object.__setattr__(self, "_slow", slow)
        object.__setattr__(self, "_periods", tuple(self._closed_periods(slow)))

    def _closed_periods(self, slow: frozenset[int]) -> list[tuple[str, int, int]]:
        """Neutralisations with an end lap.

        An open-ended period (the timing data never saw it end) ends before the next period
        starts, or at the last slow lap of its run.
        """
        periods = sorted(self.neutralisations, key=lambda p: p.start_lap)
        closed = []
        for i, period in enumerate(periods):
            end = period.end_lap
            if end is None:
                limit = periods[i + 1].start_lap - 1 if i + 1 < len(periods) else self.total_laps
                end = period.start_lap
                while end + 1 <= limit and end + 1 in slow:
                    end += 1
            closed.append((period.kind, period.start_lap, end))
        return closed

    # --- lookups ---------------------------------------------------------------------------

    def lap(self, driver: int, lap: int) -> Lap | None:
        """The driver's lap, if it was timed."""
        return self._by_driver.get(driver, {}).get(lap)

    def driver_laps(self, driver: int) -> list[Lap]:
        """The driver's laps in order."""
        return [self._by_driver[driver][n] for n in sorted(self._by_driver.get(driver, {}))]

    def driver_stints(self, driver: int) -> list[Stint]:
        """The driver's stints in order."""
        return sorted((s for s in self.stints if s.driver == driver), key=lambda s: s.number)

    def finisher(self, driver: int) -> Finisher | None:
        """The driver's classification."""
        return next((f for f in self.finishers if f.driver == driver), None)

    def code(self, driver: int) -> str:
        """The driver's three-letter code (their number if unknown)."""
        finisher = self.finisher(driver)
        return finisher.code if finisher else str(driver)

    def neutralised(self, lap: int) -> str | None:
        """Return "SC" or "VSC" when the lap ran (partly) under a neutralisation, else None."""
        for kind, start, end in self._periods:
            if start <= lap <= end:
                return kind
        return None

    def restart_lap(self, lap: int) -> bool:
        """The first lap after a neutralisation ends: cars are bunched and tyres cold."""
        return any(lap == end + 1 for _, _, end in self._periods)

    def suspended(self, driver: int, lap: int) -> bool:
        """The driver's lap includes a red-flag stoppage (see ``SUSPENDED_FACTOR``)."""
        entry = self.lap(driver, lap)
        return entry is not None and entry.time_s is not None and self._includes_stoppage(entry.time_s)

    def red_flag_stop(self, driver: int, lap: int) -> bool:
        """The driver's real lap is a pit lap next to a stoppage: a tyre change under red flag."""
        entry = self.lap(driver, lap)
        if entry is None or not (entry.pit_in or entry.pit_out):
            return False
        return any(self.suspended(driver, n) for n in (lap - 1, lap, lap + 1))

    def slow_lap(self, lap: int) -> bool:
        """The whole field was well off racing pace on this lap (see ``SLOW_FIELD_FACTOR``)."""
        return lap in self._slow

    # --- derived ---------------------------------------------------------------------------

    def race_time(self, driver: int) -> float | None:
        """Sum of the driver's lap times, when they finished every lap with a time."""
        finisher = self.finisher(driver)
        laps = self.driver_laps(driver)
        if not finisher or finisher.status != "finished" or len(laps) != self.total_laps:
            return None
        if any(lap.time_s is None for lap in laps):
            return None
        return sum(lap.time_s for lap in laps if lap.time_s is not None)

    def wet_share(self) -> float:
        """Share of laps run on intermediates or wets."""
        with_compound = [lap for lap in self.laps if lap.compound]
        if not with_compound:
            return 0.0
        return sum(lap.compound in WET_COMPOUNDS for lap in with_compound) / len(with_compound)

    def field_lap_time(self, lap: int, *, exclude_pitting: bool = True) -> float | None:
        """Median lap time of the field on one lap.

        Cars pitting on the lap are left out (unless every car pitted, as under a red flag), and
        so are laps that include a stoppage.
        """
        entries = [
            entry
            for laps in self._by_driver.values()
            if (entry := laps.get(lap)) is not None
            and entry.time_s is not None
            and not self._includes_stoppage(entry.time_s)
        ]
        running = [e for e in entries if not (e.pit_in or e.pit_out)] if exclude_pitting else entries
        times = [e.time_s for e in (running or entries) if e.time_s is not None]
        return median(times) if times else None

    def nearby_lap_time(self, driver: int, lap: int) -> float | None:
        """The lap time of the nearest car on track that ran this lap normally.

        "Normally" means no pit lap and no stoppage; "nearest" is judged by the gap to the leader
        at the end of the previous lap.

        Under a VSC or safety car lap times depend on where a car is when the neutralisation
        starts or ends, so the neighbour on track is a better stand-in than the field median.
        """
        own_before = self.lap(driver, lap - 1)
        if own_before is None or own_before.gap_to_leader_s is None:
            return self.field_lap_time(lap)
        best: tuple[float, float] | None = None
        for other, laps in self._by_driver.items():
            entry, before = laps.get(lap), laps.get(lap - 1)
            if other == driver or entry is None or before is None:
                continue
            if entry.time_s is None or entry.pit_in or entry.pit_out or before.gap_to_leader_s is None:
                continue
            if self._includes_stoppage(entry.time_s):
                continue
            distance = abs(before.gap_to_leader_s - own_before.gap_to_leader_s)
            if best is None or distance < best[0]:
                best = (distance, entry.time_s)
        return best[1] if best else self.field_lap_time(lap)

    def _includes_stoppage(self, time_s: float) -> bool:
        typical = getattr(self, "_typical", None)
        return typical is not None and time_s > SUSPENDED_FACTOR * typical
