"""RaceData lookups and the repairs it makes to imperfect timing data."""

from dataclasses import replace

import pytest

from pitwall_mcp.strategy.data import Neutralisation

from .factory import VSC_LAP_TIME, RaceSpec, Spec, build, race


def test_neutralised_restart_and_slow_laps() -> None:
    data = race(vsc=(20, 21))

    assert data.neutralised(20) == "VSC"
    assert data.neutralised(21) == "VSC"
    assert data.neutralised(22) is None
    assert data.restart_lap(22)
    assert not data.restart_lap(23)
    assert data.slow_lap(20)
    assert not data.slow_lap(30)


def test_an_open_ended_neutralisation_ends_where_the_field_is_back_to_pace() -> None:
    built = race(vsc=(20, 22))
    open_ended = replace(built, neutralisations=(Neutralisation("VSC", 20, None),))

    assert open_ended.neutralised(22) == "VSC"
    assert open_ended.neutralised(23) is None


def test_an_open_ended_neutralisation_ends_before_the_next_one() -> None:
    built = race(vsc=(20, 21))
    periods = (Neutralisation("SC", 10, None), Neutralisation("VSC", 20, 21))
    data = replace(built, neutralisations=periods)

    assert data.neutralised(10) == "SC"
    assert data.neutralised(11) is None  # lap 11 ran at racing pace


def test_red_flag_laps_are_detected() -> None:
    data = race(red_flag_lap=30)

    assert data.suspended(1, 30)
    assert not data.suspended(1, 29)
    field_time = data.field_lap_time(30)
    assert field_time is None or field_time < 200  # stoppage laps never set the field's pace


def test_lookups_and_race_time() -> None:
    drivers = [
        Spec(1, "AAA", 90, [("SOFT", 20, 0), ("MEDIUM", 30, 0)]),
        Spec(2, "BBB", 91, [("MEDIUM", 50, 0)], status="DNF"),
    ]
    data = build(RaceSpec(drivers=drivers))

    assert data.code(1) == "AAA"
    assert data.code(42) == "42"
    assert [s.compound for s in data.driver_stints(1)] == ["SOFT", "MEDIUM"]
    assert data.driver_stints(1)[0].laps == 20
    assert len(data.driver_laps(1)) == 50
    assert data.race_time(1) == pytest.approx(sum(lap.time_s or 0 for lap in data.driver_laps(1)))
    assert data.race_time(2) is None  # did not finish
    assert data.wet_share() == 0.0
    assert data.lap(1, 99) is None


def test_nearby_lap_time_uses_the_car_closest_on_track() -> None:
    data = race(vsc=(20, 21))

    near = data.nearby_lap_time(2, 20)

    assert near == pytest.approx(VSC_LAP_TIME, abs=0.5)


def test_missing_lap_times_and_empty_compounds() -> None:
    built = race()
    without_times = replace(built, laps=tuple(replace(lap, time_s=None, compound=None) for lap in built.laps))

    assert without_times.field_lap_time(10) is None
    assert without_times.wet_share() == 0.0
    assert without_times.nearby_lap_time(1, 10) is None
    assert without_times.race_time(1) is None
