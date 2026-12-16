"""The simulator replays real races and compares plans deterministically."""

from dataclasses import replace

import pytest

from pitwall_mcp.strategy import model, pitloss
from pitwall_mcp.strategy.data import RaceData, Stint
from pitwall_mcp.strategy.model import ModelError
from pitwall_mcp.strategy.simulate import StintPlan, actual_plan, compare, simulate

from .factory import TRUTH_DEGRADATION, TRUTH_OFFSET, TRUTH_PIT_LOSS, RaceSpec, Spec, build, race
from .test_model import PRIORS


def setup(**kwargs: object) -> tuple[RaceData, model.LapTimeModel, pitloss.PitLoss]:
    data = race(**kwargs)
    return data, model.fit(data, PRIORS), pitloss.race_pit_loss(data)


def test_replaying_the_real_strategy_reproduces_the_race_time() -> None:
    data, fitted, loss = setup()

    for finisher in data.finishers:
        simulated = simulate(data, fitted, loss, finisher.driver, actual_plan(data, finisher.driver))
        assert simulated.total_s == pytest.approx(data.race_time(finisher.driver), abs=2.0)


def test_comparing_plans_matches_the_model_arithmetic() -> None:
    data, fitted, loss = setup()
    # Driver 6 ran MEDIUM 18 + MEDIUM 32. A one-stop MEDIUM 25 + HARD 25 instead:
    comparison = compare(data, fitted, loss, 6, [StintPlan("MEDIUM", 25), StintPlan("HARD", 25)])

    def stint_cost(compound: str, laps: int) -> float:
        return laps * TRUTH_OFFSET[compound] + TRUTH_DEGRADATION[compound] * laps * (laps - 1) / 2

    expected = (
        stint_cost("MEDIUM", 25)
        + stint_cost("HARD", 25)
        - stint_cost("MEDIUM", 18)
        - stint_cost("MEDIUM", 32)
    )
    # lap 1 is real in both plans, so its compound terms cancel; allow for fit error
    assert comparison.delta_s == pytest.approx(expected, abs=1.0)
    assert comparison.real_race_time_s == pytest.approx(data.race_time(6))
    assert abs(comparison.model_error_s or 0) < 2.0
    assert comparison.estimated_position is not None
    assert comparison.real_position == data.finisher(6).position  # type: ignore[union-attr]
    assert any("traffic" in note for note in comparison.notes)


def test_an_extra_stop_costs_the_pit_loss() -> None:
    data, fitted, loss = setup()

    one = simulate(data, fitted, loss, 1, [StintPlan("MEDIUM", 25), StintPlan("HARD", 25)])
    two = simulate(
        data, fitted, loss, 1, [StintPlan("MEDIUM", 25), StintPlan("HARD", 12), StintPlan("HARD", 13)]
    )

    assert len(two.stops) == 2
    gain_from_fresh_tyres = TRUTH_DEGRADATION["HARD"] * (13 * 12)  # 13 laps on newer tyres
    assert two.total_s - one.total_s == pytest.approx(TRUTH_PIT_LOSS - gain_from_fresh_tyres, abs=1.0)


def test_a_stop_under_the_vsc_is_cheaper_than_under_green() -> None:
    data, fitted, loss = setup(vsc=(25, 26))

    under_vsc = simulate(data, fitted, loss, 1, [StintPlan("MEDIUM", 25), StintPlan("HARD", 25)])
    under_green = simulate(data, fitted, loss, 1, [StintPlan("MEDIUM", 30), StintPlan("HARD", 20)])

    assert under_vsc.stops[0].condition.startswith("VSC")
    assert under_green.stops[0].condition == "green"
    assert under_vsc.stops[0].loss_s < under_green.stops[0].loss_s


def test_a_tyre_change_under_red_flag_is_free() -> None:
    drivers = [Spec(n, f"D{n}", 90 + 0.1 * n, [("MEDIUM", 29, 0), ("HARD", 21, 0)]) for n in range(1, 7)] + [
        Spec(n, f"D{n}", 90 + 0.1 * n, [("SOFT", 15, 0), ("HARD", 35, 0)]) for n in range(7, 11)
    ]
    data = build(RaceSpec(drivers=drivers, red_flag_lap=30))
    fitted, loss = model.fit(data, PRIORS), pitloss.race_pit_loss(data)

    replay = simulate(data, fitted, loss, 1, actual_plan(data, 1))

    assert replay.stops[0].condition == "red flag"
    assert replay.stops[0].loss_s == 0.0
    assert replay.total_s == pytest.approx(data.race_time(1), abs=2.0)


def test_notes_for_one_compound_priors_and_extrapolation() -> None:
    drivers = [
        Spec(n, f"D{n}", 90 + 0.1 * n, [("SOFT", 12 + 2 * n, 0), ("MEDIUM", 38 - 2 * n, 0)])
        for n in range(1, 9)
    ]
    data = build(RaceSpec(drivers=drivers))
    fitted, loss = model.fit(data, PRIORS), pitloss.race_pit_loss(data)

    hard = simulate(data, fitted, loss, 1, [StintPlan("HARD", 50)])
    long_medium = simulate(data, fitted, loss, 1, [StintPlan("SOFT", 5), StintPlan("MEDIUM", 45)])

    assert any("one compound" in n for n in hard.notes)
    assert any("HARD parameters come from priors" in n for n in hard.notes)
    assert any("tyre age 44" in n and "extrapolated" in n for n in long_medium.notes)


@pytest.mark.parametrize(
    ("plan", "message"),
    [
        ([], "at least one stint"),
        ([StintPlan("SOFT", 10)] * 6, "At most 5 stints"),
        ([StintPlan("WET", 50)], "Compound WET is not modelled"),
        ([StintPlan("SOFT", 0), StintPlan("MEDIUM", 50)], "at least one lap"),
        ([StintPlan("SOFT", 20)], "add up to 20 laps; the race was 50"),
    ],
)
def test_invalid_plans_are_refused(plan: list[StintPlan], message: str) -> None:
    data, fitted, loss = setup()
    with pytest.raises(ModelError, match=message):
        simulate(data, fitted, loss, 1, plan)


def test_a_driver_without_pace_or_stints_is_refused() -> None:
    data, fitted, loss = setup()
    with pytest.raises(ModelError, match="too few clean laps"):
        simulate(data, fitted, loss, 99, [StintPlan("SOFT", 50)])
    with pytest.raises(ModelError, match="No stints for 99"):
        actual_plan(data, 99)


def test_actual_plan_aligns_stops_with_the_pit_in_flag() -> None:
    data = race()
    # Shift driver 1's first stint end one lap early, as the timing data sometimes does.
    shifted = []
    for stint in data.stints:
        if stint.driver == 1 and stint.number == 1:
            stint = Stint(1, 1, stint.compound, stint.lap_start, stint.lap_end - 1, stint.tyre_age_at_start)
        elif stint.driver == 1 and stint.number == 2:
            stint = Stint(1, 2, stint.compound, stint.lap_start - 1, stint.lap_end, stint.tyre_age_at_start)
        shifted.append(stint)
    off_by_one = replace(data, stints=tuple(shifted))

    plan = actual_plan(off_by_one, 1)

    assert [s.laps for s in plan] == [20, 30]


def test_a_gap_in_the_stint_data_is_refused() -> None:
    data = race()
    gappy = replace(data, stints=tuple(s for s in data.stints if not (s.driver == 1 and s.number == 1)))
    with pytest.raises(ModelError, match="gap at lap 1"):
        actual_plan(gappy, 1)


def test_no_position_for_a_driver_who_did_not_finish() -> None:
    data = race()
    retired = replace(data, laps=tuple(lap for lap in data.laps if not (lap.driver == 2 and lap.lap == 50)))
    fitted, loss = model.fit(retired, PRIORS), pitloss.race_pit_loss(retired)

    comparison = compare(retired, fitted, loss, 2, [StintPlan("SOFT", 14), StintPlan("HARD", 36)])

    assert comparison.estimated_position is None
    assert any("did not complete" in n for n in comparison.notes)


def test_neutralised_laps_fall_back_to_the_field_without_gaps() -> None:
    data = race(vsc=(25, 26))
    no_gaps = replace(data, laps=tuple(replace(lap, gap_to_leader_s=None) for lap in data.laps))
    fitted, loss = model.fit(no_gaps, PRIORS), pitloss.race_pit_loss(no_gaps)

    result = simulate(no_gaps, fitted, loss, 1, [StintPlan("MEDIUM", 30), StintPlan("HARD", 20)])

    assert result.total_s > 0
