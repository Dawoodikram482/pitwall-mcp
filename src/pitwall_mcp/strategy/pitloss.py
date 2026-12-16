"""Time lost to a pit stop, measured from the race's real stops.

A stop costs more than its pit lane time: the car slows for the pit entry, runs the limited
lane, stops, and rejoins on cold tyres. So the loss is measured over the in-lap and out-lap
together:

- Under green flag: (in-lap + out-lap) - (the driver's clean lap before + clean lap after).
  Using the driver's own neighbouring laps cancels their pace, fuel and tyre state.
- Under a VSC or safety car lap times are not comparable between cars (everyone is slowed
  by different amounts while closing up), so the loss is how much the driver's gap to the
  leader grew over the in-lap and out-lap, minus the median growth for cars that did not
  stop on those laps. Everyone is slowed, so the stop costs less: that is why teams pit
  under neutralisations.

Stops costing less than ``MIN_LOSS_S`` or more than ``MAX_LOSS_S`` are data errors, drive-
through penalties or repairs, and are left out of the medians.
"""

from dataclasses import dataclass
from statistics import median

from pitwall_mcp.strategy.data import RaceData

MIN_LOSS_S = 5.0
MAX_LOSS_S = 45.0
CONDITIONS = ("green", "VSC", "SC")
MIN_STOPS = {"green": 3, "VSC": 2, "SC": 2}
"""Fewer measured stops than this and the condition's median is not trusted."""


@dataclass(frozen=True)
class StopLoss:
    """One measured stop."""

    driver: int
    lap: int  # the in-lap
    condition: str  # green, VSC or SC
    loss_s: float


@dataclass(frozen=True)
class PitLoss:
    """Median loss per condition, the stops behind it, and where the numbers came from."""

    green_s: float | None
    vsc_s: float | None
    sc_s: float | None
    stops: tuple[StopLoss, ...]
    source: str

    def for_condition(self, condition: str) -> float | None:
        """The loss for a stop under ``condition`` (green, VSC or SC)."""
        value = {"green": self.green_s, "VSC": self.vsc_s, "SC": self.sc_s}[condition]
        if value is None and condition != "green" and self.green_s is not None:
            # No stop under this neutralisation was measured: the textbook ratio of roughly
            # half (VSC) or 40% (SC) of a green stop is safer than assuming it is free.
            value = self.green_s * (0.55 if condition == "VSC" else 0.45)
        return value

    def merged_with(self, fallback: "PitLoss") -> "PitLoss":
        """Fill conditions without measured stops from ``fallback`` (e.g. the circuit history)."""
        return PitLoss(
            green_s=self.green_s if self.green_s is not None else fallback.green_s,
            vsc_s=self.vsc_s if self.vsc_s is not None else fallback.vsc_s,
            sc_s=self.sc_s if self.sc_s is not None else fallback.sc_s,
            stops=self.stops,
            source=self.source if self.green_s is not None else f"{self.source}, then {fallback.source}",
        )


def measure(race: RaceData) -> list[StopLoss]:
    """The loss of every stop in the race that can be measured."""
    losses = []
    for lap in race.laps:
        if not lap.pit_in or lap.time_s is None:
            continue
        out = race.lap(lap.driver, lap.lap + 1)
        if out is None or out.time_s is None:
            continue
        both = lap.time_s + out.time_s
        condition = race.neutralised(lap.lap) or race.neutralised(lap.lap + 1) or "green"
        if condition == "green":
            before, after = race.lap(lap.driver, lap.lap - 1), race.lap(lap.driver, lap.lap + 2)
            if not _clean(race, before) or not _clean(race, after):
                continue
            reference = (before.time_s or 0.0) + (after.time_s or 0.0)  # type: ignore[union-attr]
        else:
            neutral_loss = _gap_loss(race, lap.driver, lap.lap)
            if neutral_loss is None:
                continue
            if MIN_LOSS_S <= neutral_loss <= MAX_LOSS_S:
                losses.append(
                    StopLoss(
                        driver=lap.driver, lap=lap.lap, condition=condition, loss_s=round(neutral_loss, 3)
                    )
                )
            continue
        loss = both - reference
        if MIN_LOSS_S <= loss <= MAX_LOSS_S:
            losses.append(
                StopLoss(driver=lap.driver, lap=lap.lap, condition=condition, loss_s=round(loss, 3))
            )
    return losses


def summarise(stops: list[StopLoss], source: str) -> PitLoss:
    """Medians per condition, when enough stops were measured."""

    def med(condition: str) -> float | None:
        values = [s.loss_s for s in stops if s.condition == condition]
        return round(median(values), 3) if len(values) >= MIN_STOPS[condition] else None

    return PitLoss(green_s=med("green"), vsc_s=med("VSC"), sc_s=med("SC"), stops=tuple(stops), source=source)


def race_pit_loss(race: RaceData) -> PitLoss:
    """The race's own pit loss per condition."""
    return summarise(measure(race), source=f"{race.year} {race.event}")


def _gap_loss(race: RaceData, driver: int, in_lap: int) -> float | None:
    """How much more the driver's gap to the leader grew than other cars' did.

    The window runs from before the in-lap to after the out-lap; the comparison is the median
    growth of cars that did not stop in that window.
    """

    def growth(d: int) -> float | None:
        before, after = race.lap(d, in_lap - 1), race.lap(d, in_lap + 1)
        if before is None or after is None or before.gap_to_leader_s is None or after.gap_to_leader_s is None:
            return None
        return after.gap_to_leader_s - before.gap_to_leader_s

    own = growth(driver)
    if own is None:
        return None
    others = []
    for other in {lap.driver for lap in race.laps} - {driver}:
        window = [race.lap(other, n) for n in (in_lap, in_lap + 1)]
        if any(w is None or w.pit_in or w.pit_out for w in window):
            continue
        if (g := growth(other)) is not None:
            others.append(g)
    if len(others) < 3:
        return None
    return own - median(others)


def _clean(race: RaceData, lap: object) -> bool:
    from pitwall_mcp.strategy.data import Lap

    return (
        isinstance(lap, Lap)
        and lap.time_s is not None
        and not lap.pit_in
        and not lap.pit_out
        and race.neutralised(lap.lap) is None
        and not race.restart_lap(lap.lap)
        and not race.slow_lap(lap.lap)
    )
