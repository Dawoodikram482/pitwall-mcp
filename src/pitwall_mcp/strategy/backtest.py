"""Backtest the strategy model against real races.

Three questions, each answered on every modelled race:

1. **Does it predict lap times it has not seen?** Each stint with enough clean laps is held
   out, the model is refitted without it, and the stint's laps are predicted. The baseline is
   what you would guess without a tyre model: the driver's median clean lap from their other
   stints. The model must beat it.
2. **Does it replay whole races?** Every finisher's real strategy is simulated and compared
   with their real race time.
3. **How stable is pit loss?** Each race's green-flag loss against the median of the same
   circuit's other races (only when the circuit appears more than once).

Run it with ``uv run poe backtest`` (all loaded races) or
``uv run python -m pitwall_mcp.strategy.backtest --from-year 2026 --output docs/backtest.md``.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean, median

from pitwall_mcp.strategy import model as lap_model
from pitwall_mcp.strategy import pitloss
from pitwall_mcp.strategy.data import RaceData
from pitwall_mcp.strategy.model import CompoundPriors, LapTimeModel, ModelError
from pitwall_mcp.strategy.simulate import actual_plan, simulate

MIN_HELD_OUT_LAPS = 8
PRIORS_FILE = Path(__file__).with_name("priors.json")


@dataclass(frozen=True)
class StintResult:
    """One held-out stint: the model's and the baseline's lap time error."""

    driver: str
    stint: int
    compound: str
    laps: int
    model_mae_s: float
    baseline_mae_s: float
    model_bias_s: float


@dataclass(frozen=True)
class ReplayResult:
    """One finisher's real race time against the simulation of their real strategy."""

    driver: str
    real_s: float
    simulated_s: float

    @property
    def error_s(self) -> float:
        """Simulated minus real; negative means the model is faster than reality."""
        return self.simulated_s - self.real_s


@dataclass
class RaceResult:
    """Everything the backtest measured for one race."""

    session_key: int
    year: int
    event: str
    circuit_key: int | None
    modelled: bool
    reason: str | None = None
    lap_mae_s: float | None = None
    fuel_s_per_lap: float | None = None
    compounds: dict[str, tuple[float, float, str]] = field(default_factory=dict)
    stints: list[StintResult] = field(default_factory=list)
    replays: list[ReplayResult] = field(default_factory=list)
    green_pit_loss_s: float | None = None


@dataclass
class Report:
    """The backtest of a set of races."""

    races: list[RaceResult]
    priors: CompoundPriors
    generated: str
    skipped: list[tuple[str, str]] = field(default_factory=list)
    """Races that could not be loaded: (name, reason)."""

    @property
    def modelled(self) -> list[RaceResult]:
        """The races the model could fit."""
        return [r for r in self.races if r.modelled]


def backtest_race(
    race: RaceData, priors: CompoundPriors, fallback_loss: pitloss.PitLoss | None = None
) -> RaceResult:
    """Fit, hold out stints and replay finishers for one race."""
    result = RaceResult(
        session_key=race.session_key,
        year=race.year,
        event=race.event,
        circuit_key=race.circuit_key,
        modelled=False,
    )
    loss = pitloss.race_pit_loss(race)
    result.green_pit_loss_s = loss.green_s
    try:
        fitted = lap_model.fit(race, priors)
    except ModelError as exc:
        result.reason = str(exc)
        return result
    result.modelled = True
    result.lap_mae_s = round(fitted.residual_mae_s, 3)
    result.fuel_s_per_lap = round(fitted.fuel_s_per_lap, 4)
    result.compounds = {
        c: (round(p.offset_s, 3), round(p.degradation_s_per_lap, 4), p.source)
        for c, p in fitted.compounds.items()
    }
    result.stints = _held_out_stints(race, priors)
    full_loss = loss.merged_with(fallback_loss) if fallback_loss else loss
    result.replays = _replays(race, fitted, full_loss)
    return result


def run(
    races: Sequence[RaceData],
    priors: CompoundPriors | None = None,
    skipped: list[tuple[str, str]] | None = None,
) -> Report:
    """Backtest every race. Without ``priors``, they are derived from these races first."""
    if priors is None:
        priors = derive_priors(races)
    losses = {race.session_key: pitloss.race_pit_loss(race) for race in races}
    results = [backtest_race(race, priors, _fallback_loss(race, races, losses)) for race in races]
    return Report(
        races=results, priors=priors, generated=datetime.now(UTC).strftime("%Y-%m-%d"), skipped=skipped or []
    )


def _fallback_loss(
    race: RaceData, races: Sequence[RaceData], losses: dict[int, pitloss.PitLoss]
) -> pitloss.PitLoss:
    """For conditions this race did not measure: the circuit's other races, then all races."""
    same = [
        s
        for r in races
        if r.circuit_key == race.circuit_key and r.session_key != race.session_key
        for s in losses[r.session_key].stops
    ]
    everywhere = [s for r in races for s in losses[r.session_key].stops]
    circuit = pitloss.summarise(same, source="the same circuit's other races")
    overall = pitloss.summarise(everywhere, source=f"the median of {len(races)} races")
    return circuit.merged_with(overall)


def derive_priors(races: Sequence[RaceData]) -> CompoundPriors:
    """Compound priors from fitting each race on its own."""
    fits: list[LapTimeModel] = []
    for race in races:
        try:
            fits.append(lap_model.fit(race))
        except ModelError:
            continue
    years = sorted({r.year for r in races})
    span = f"{years[0]}-{years[-1]}" if len(years) > 1 else str(years[0]) if years else "no"
    return CompoundPriors.from_models(fits, source=f"the median of {len(fits)} dry races ({span})")


# --- the three checks --------------------------------------------------------------------------


def _held_out_stints(race: RaceData, priors: CompoundPriors) -> list[StintResult]:
    all_clean = lap_model.clean_laps(race)
    results = []
    for stint in race.stints:
        held = [lap for lap in all_clean if lap.driver == stint.driver and lap.stint == stint.number]
        others = [lap for lap in all_clean if lap.driver == stint.driver and lap.stint != stint.number]
        if len(held) < MIN_HELD_OUT_LAPS or len(others) < MIN_HELD_OUT_LAPS:
            continue
        try:
            fitted = lap_model.fit(race, priors, exclude=frozenset({(stint.driver, stint.number)}))
            predicted = [
                fitted.lap_time(lap.driver, lap.compound or "", lap.tyre_age or 0, lap.lap) for lap in held
            ]
        except ModelError:
            continue
        actual = [lap.time_s or 0.0 for lap in held]
        baseline = median(lap.time_s or 0.0 for lap in others)
        errors = [p - a for p, a in zip(predicted, actual, strict=True)]
        results.append(
            StintResult(
                driver=race.code(stint.driver),
                stint=stint.number,
                compound=stint.compound or "?",
                laps=len(held),
                model_mae_s=round(mean(abs(e) for e in errors), 3),
                baseline_mae_s=round(mean(abs(baseline - a) for a in actual), 3),
                model_bias_s=round(mean(errors), 3),
            )
        )
    return results


def _replays(race: RaceData, fitted: LapTimeModel, loss: pitloss.PitLoss) -> list[ReplayResult]:
    results = []
    for finisher in race.finishers:
        real = race.race_time(finisher.driver)
        if real is None or finisher.driver not in fitted.pace_s:
            continue
        try:
            simulated = simulate(race, fitted, loss, finisher.driver, actual_plan(race, finisher.driver))
        except ModelError:
            continue
        results.append(
            ReplayResult(driver=finisher.code, real_s=round(real, 3), simulated_s=simulated.total_s)
        )
    return results


# --- report --------------------------------------------------------------------------------------


def summary(report: Report) -> dict[str, float | int]:
    """The headline numbers of a backtest."""
    stints = [s for r in report.modelled for s in r.stints]
    replays = [p for r in report.modelled for p in r.replays]
    relative = [abs(p.error_s) / p.real_s for p in replays]
    pit = _pit_loss_stability(report)
    return {
        "races": len(report.races),
        "modelled": len(report.modelled),
        "held_out_stints": len(stints),
        "held_out_laps": sum(s.laps for s in stints),
        "lap_mae_model_s": round(_weighted(stints, "model_mae_s"), 3) if stints else 0.0,
        "lap_mae_baseline_s": round(_weighted(stints, "baseline_mae_s"), 3) if stints else 0.0,
        "stints_model_better": sum(s.model_mae_s < s.baseline_mae_s for s in stints),
        "replays": len(replays),
        "replay_median_abs_error_s": round(median(abs(p.error_s) for p in replays), 2) if replays else 0.0,
        "replay_median_bias_s": round(median(p.error_s for p in replays), 2) if replays else 0.0,
        "replay_median_abs_error_pct": round(100 * median(relative), 3) if relative else 0.0,
        "pit_loss_circuits_compared": len(pit),
        "pit_loss_median_abs_diff_s": round(median(abs(d) for d in pit), 2) if pit else 0.0,
    }


def _weighted(stints: list[StintResult], name: str) -> float:
    total: float = sum(float(getattr(s, name)) * s.laps for s in stints)
    return total / sum(s.laps for s in stints)


def _pit_loss_stability(report: Report) -> list[float]:
    diffs = []
    for race in report.races:
        if race.green_pit_loss_s is None or race.circuit_key is None:
            continue
        others = [
            r.green_pit_loss_s
            for r in report.races
            if r.circuit_key == race.circuit_key and r.session_key != race.session_key and r.green_pit_loss_s
        ]
        if others:
            diffs.append(race.green_pit_loss_s - median(others))
    return diffs


def render(report: Report) -> str:
    """The backtest as a Markdown report."""
    s = summary(report)
    years = sorted({r.year for r in report.races})
    span = f"{years[0]}-{years[-1]}" if len(years) > 1 else (str(years[0]) if years else "-")
    lines = [
        f"# Strategy model backtest ({span})",
        "",
        f"Generated {report.generated} by `pitwall_mcp.strategy.backtest` from {s['races']} races "
        f"({s['modelled']} modelled). Regenerate with `uv run poe backtest`.",
        "",
        "## Summary",
        "",
        "| Check | Result |",
        "| --- | --- |",
        f"| Held-out stints | {s['held_out_stints']} stints, {s['held_out_laps']} laps |",
        f"| Lap time error, model | {s['lap_mae_model_s']} s per lap (mean absolute) |",
        "| Lap time error, baseline (driver's median lap, no tyre model) | "
        f"{s['lap_mae_baseline_s']} s per lap |",
        "| Stints where the model beats the baseline | "
        f"{s['stints_model_better']} of {s['held_out_stints']} |",
        f"| Race replays (real strategy, simulated) | {s['replays']} finishers |",
        f"| Race time error, median absolute | {s['replay_median_abs_error_s']} s "
        f"({s['replay_median_abs_error_pct']}% of race time) |",
        f"| Race time bias, median (simulated - real) | {s['replay_median_bias_s']} s |",
        "| Green pit loss vs same circuit's other races | "
        + (
            f"median difference {s['pit_loss_median_abs_diff_s']} s "
            f"over {s['pit_loss_circuits_compared']} races |"
            if s["pit_loss_circuits_compared"]
            else "needs a circuit raced in more than one season |"
        ),
        "",
        "How to read it: the lap error is the model's quality on laps it did not see. The race bias",
        "is negative because the model predicts clean-air pace and real races lose time in traffic;",
        "comparing two plans for the same driver cancels it.",
        "",
        "## Priors",
        "",
        f"Used where a race had too little of a compound: {report.priors.source}.",
        "",
        "| Compound | Offset vs medium | Degradation per lap |",
        "| --- | --- | --- |",
    ]
    lines += [f"| {c} | {o:+.3f} s | {d:.4f} s |" for c, (o, d) in sorted(report.priors.params.items())]
    if report.priors.fuel_s_per_lap is not None:
        lines += ["", f"Fuel and track effect: {report.priors.fuel_s_per_lap:+.4f} s per lap."]
    lines += [
        "",
        "## Per race",
        "",
        "| Race | Lap MAE | Held-out MAE (baseline) | Replay median error | Green pit loss "
        "| Compounds (offset / degradation) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for race in report.races:
        name = f"{race.year} {race.event}"
        if not race.modelled:
            lines.append(f"| {name} | not modelled: {race.reason} | | | {_s(race.green_pit_loss_s)} | |")
            continue
        held = (
            f"{_weighted(race.stints, 'model_mae_s'):.3f} ({_weighted(race.stints, 'baseline_mae_s'):.3f})"
            if race.stints
            else "-"
        )
        replay = f"{median(p.error_s for p in race.replays):+.1f} s" if race.replays else "-"
        compounds = ", ".join(
            f"{c[0]} {o:+.2f}/{d:.3f}" + ("" if src == "race" else " (prior)")
            for c, (o, d, src) in race.compounds.items()
        )
        lines.append(
            f"| {name} | {race.lap_mae_s:.3f} | {held} | {replay} "
            f"| {_s(race.green_pit_loss_s)} | {compounds} |"
        )
    if report.skipped:
        lines += ["", "## Not loaded", ""]
        lines += [f"- {name}: {reason}" for name, reason in report.skipped]
    return "\n".join(lines) + "\n"


def _s(value: float | None) -> str:
    return f"{value:.1f} s" if value is not None else "-"


def priors_json(priors: CompoundPriors, pit_loss: pitloss.PitLoss) -> str:
    """The priors file shipped with the package, as JSON."""
    return (
        json.dumps(
            {
                "source": priors.source,
                "fuel_s_per_lap": _r(priors.fuel_s_per_lap),
                "compounds": {
                    c: {"offset_s": _r(o), "degradation_s_per_lap": _r(d)}
                    for c, (o, d) in priors.params.items()
                },
                "pit_loss": {
                    "source": pit_loss.source,
                    "green_s": pit_loss.green_s,
                    "vsc_s": pit_loss.vsc_s,
                    "sc_s": pit_loss.sc_s,
                },
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def _r(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


def load_priors(path: Path = PRIORS_FILE) -> tuple[CompoundPriors, pitloss.PitLoss]:
    """The priors shipped with the package (written by ``--write-priors``)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    priors = CompoundPriors(
        params={c: (v["offset_s"], v["degradation_s_per_lap"]) for c, v in data["compounds"].items()},
        fuel_s_per_lap=data["fuel_s_per_lap"],
        source=data["source"],
    )
    loss = data["pit_loss"]
    return priors, pitloss.PitLoss(
        green_s=loss["green_s"], vsc_s=loss["vsc_s"], sc_s=loss["sc_s"], stops=(), source=loss["source"]
    )


def overall_pit_loss(races: Sequence[RaceData]) -> pitloss.PitLoss:
    """Pit loss per condition over every measured stop in ``races``."""
    stops = [s for race in races for s in pitloss.measure(race)]
    return pitloss.summarise(stops, source=f"the median of {len(stops)} stops in {len(races)} races")


# --- command line ---------------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    """Run the backtest from the command line."""
    from pitwall_mcp.config import Settings
    from pitwall_mcp.domain.errors import F1DataError
    from pitwall_mcp.server import make_engine
    from pitwall_mcp.services.f1_data import F1Data

    parser = argparse.ArgumentParser(
        prog="python -m pitwall_mcp.strategy.backtest", description=__doc__.split("\n")[0]
    )
    parser.add_argument("--from-year", type=int, default=None, help="First season (default: all)")
    parser.add_argument("--to-year", type=int, default=None, help="Last season (default: all)")
    parser.add_argument("--output", type=Path, default=None, help="Write the Markdown report here")
    parser.add_argument("--json", type=Path, default=None, help="Write per-race results as JSON here")
    parser.add_argument(
        "--write-priors", action="store_true", help=f"Update {PRIORS_FILE.name} from these races"
    )
    args = parser.parse_args(argv)

    f1 = F1Data(make_engine(Settings()), statement_timeout_ms=60_000)
    sessions = [
        s
        for s in reversed(f1.races())
        if (args.from_year is None or s.year >= args.from_year)
        and (args.to_year is None or s.year <= args.to_year)
    ]
    races, skipped = [], []
    for i, session in enumerate(sessions, 1):
        name = f"{session.year} {session.event}"
        print(f"[{i}/{len(sessions)}] loading {name}", file=sys.stderr)
        try:
            races.append(f1.race_data(session.session_key))
        except F1DataError as exc:
            skipped.append((name, str(exc)))
    report = run(races, skipped=skipped)
    text = render(report)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text)
    if args.json:
        args.json.write_text(
            json.dumps([asdict(r) for r in report.races], indent=2, default=str), encoding="utf-8"
        )
    if args.write_priors:
        PRIORS_FILE.write_text(priors_json(report.priors, overall_pit_loss(races)), encoding="utf-8")
        print(f"priors written to {PRIORS_FILE}", file=sys.stderr)
    print(json.dumps(summary(report), indent=2), file=sys.stderr)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
