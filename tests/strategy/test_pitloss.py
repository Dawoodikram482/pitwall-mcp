"""Pit loss is measured from real stops and falls back sensibly where none were measured."""

import pytest

from pitwall_mcp.strategy import pitloss
from pitwall_mcp.strategy.pitloss import PitLoss, StopLoss

from .factory import TRUTH_PIT_LOSS, TRUTH_VSC_PIT_LOSS, race


def test_green_flag_loss_is_recovered() -> None:
    loss = pitloss.race_pit_loss(race())

    assert loss.green_s == pytest.approx(TRUTH_PIT_LOSS, abs=0.5)
    assert loss.vsc_s is None
    assert loss.sc_s is None
    assert loss.source == "2026 Test Grand Prix"


def test_a_stop_under_the_vsc_costs_less() -> None:
    loss = pitloss.race_pit_loss(race(vsc=(19, 21)))

    assert loss.vsc_s == pytest.approx(TRUTH_VSC_PIT_LOSS, abs=1.5)
    assert loss.vsc_s < loss.green_s  # type: ignore[operator]


def test_too_few_stops_give_no_median_and_conditions_fall_back() -> None:
    few = pitloss.summarise([StopLoss(1, 10, "VSC", 12.0)], source="one stop")
    loss = PitLoss(green_s=20.0, vsc_s=None, sc_s=None, stops=(), source="race")

    assert few.vsc_s is None
    assert loss.for_condition("green") == 20.0
    assert loss.for_condition("VSC") == pytest.approx(11.0)  # 55% of a green stop
    assert loss.for_condition("SC") == pytest.approx(9.0)  # 45%
    assert PitLoss(None, None, None, (), "none").for_condition("VSC") is None


def test_merging_fills_only_the_gaps() -> None:
    race_loss = PitLoss(green_s=None, vsc_s=15.0, sc_s=None, stops=(), source="race")
    circuit = PitLoss(green_s=21.0, vsc_s=12.0, sc_s=10.0, stops=(), source="circuit")

    merged = race_loss.merged_with(circuit)

    assert (merged.green_s, merged.vsc_s, merged.sc_s) == (21.0, 15.0, 10.0)
    assert merged.source == "race, then circuit"
    assert PitLoss(20.0, None, None, (), "race").merged_with(circuit).source == "race"


def test_penalties_and_repairs_are_left_out() -> None:
    stops = pitloss.measure(race())

    assert all(pitloss.MIN_LOSS_S <= s.loss_s <= pitloss.MAX_LOSS_S for s in stops)
    assert {s.condition for s in stops} == {"green"}
