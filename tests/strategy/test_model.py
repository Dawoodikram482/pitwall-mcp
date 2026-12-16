"""The lap-time model recovers known parameters and refuses what it cannot model."""

from dataclasses import replace

import pytest

from pitwall_mcp.strategy import model
from pitwall_mcp.strategy.model import CompoundPriors, ModelError

from .factory import TRUTH_DEGRADATION, TRUTH_FUEL, TRUTH_OFFSET, RaceSpec, Spec, build, default_drivers, race

PRIORS = CompoundPriors(
    params={"SOFT": (-0.5, 0.08), "MEDIUM": (0.0, 0.05), "HARD": (0.3, 0.04)},
    fuel_s_per_lap=-0.05,
    source="priors",
)


def test_recovers_the_true_parameters() -> None:
    fitted = model.fit(race())

    assert fitted.fuel_s_per_lap == pytest.approx(TRUTH_FUEL, abs=0.003)
    for compound, params in fitted.compounds.items():
        assert params.source == "race"
        assert params.offset_s == pytest.approx(TRUTH_OFFSET[compound], abs=0.05)
        assert params.degradation_s_per_lap == pytest.approx(TRUTH_DEGRADATION[compound], abs=0.004)
    assert fitted.residual_mae_s < 0.06
    assert fitted.pace_s[1] < fitted.pace_s[12]  # driver 1 is 1.65 s quicker per lap by construction
    assert fitted.lap_time(1, "MEDIUM", 0, 0) == pytest.approx(90.0, abs=0.1)


def test_a_compound_with_too_few_stints_comes_from_the_priors() -> None:
    drivers = [
        Spec(n, f"D{n}", 90 + 0.1 * n, [("SOFT", 12 + 2 * n, 0), ("MEDIUM", 38 - 2 * n, 0)])
        for n in range(1, 9)
    ] + [Spec(9, "D9", 91, [("MEDIUM", 25, 0), ("HARD", 25, 0)])]
    one_hard = build(RaceSpec(drivers=drivers))

    without = model.fit(one_hard)
    with_priors = model.fit(one_hard, PRIORS)

    assert "HARD" not in without.compounds
    assert with_priors.compounds["HARD"].source == "priors"
    assert with_priors.compounds["HARD"].offset_s == pytest.approx(0.3)
    assert with_priors.fitted("SOFT")
    assert not with_priors.fitted("HARD")


def test_without_medium_running_the_offsets_are_related_to_the_medium_through_the_priors() -> None:
    drivers = [
        Spec(n, f"D{n}", 90 + 0.1 * n, [("SOFT", 12 + 2 * n, 0), ("HARD", 38 - 2 * n, 0)])
        for n in range(1, 9)
    ]
    no_medium = build(RaceSpec(drivers=drivers))

    fitted = model.fit(no_medium, PRIORS)

    # HARD was the reference; it is placed at the prior's +0.3 vs the medium.
    assert fitted.compounds["HARD"].offset_s == pytest.approx(0.3)
    assert fitted.compounds["SOFT"].offset_s == pytest.approx(
        0.3 + (TRUTH_OFFSET["SOFT"] - TRUTH_OFFSET["HARD"]), abs=0.05
    )
    with pytest.raises(ModelError, match="No medium running"):
        model.fit(no_medium)


def test_a_wet_race_is_refused() -> None:
    dry = race()
    wet = replace(
        dry, laps=tuple(replace(lap, compound="INTERMEDIATE") if lap.lap <= 10 else lap for lap in dry.laps)
    )

    with pytest.raises(ModelError, match="intermediates or wets for 20% of laps"):
        model.fit(wet)


def test_too_little_data_is_refused() -> None:
    drivers = [Spec(1, "D1", 90, [("SOFT", 5, 0), ("MEDIUM", 5, 0)])]
    with pytest.raises(ModelError, match="Too few clean laps"):
        model.fit(build(RaceSpec(drivers=drivers, total_laps=10)))


def test_an_implausible_compound_is_refitted_from_the_priors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model, "DEGRADATION_RANGE", (-0.03, 0.06))  # makes the soft's 0.09 "implausible"

    fitted = model.fit(race(), PRIORS)

    assert fitted.compounds["SOFT"].source == "priors"
    assert fitted.fitted("MEDIUM")
    assert fitted.fitted("HARD")


def test_an_implausible_medium_leaves_the_race_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model, "DEGRADATION_RANGE", (-0.03, 0.02))

    with pytest.raises(ModelError, match="do not fit the model plausibly"):
        model.fit(race(), PRIORS)


def test_an_implausible_fuel_effect_is_replaced_by_the_prior(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model, "FUEL_RANGE", (-0.02, 0.0))

    fitted = model.fit(race(), PRIORS)

    assert fitted.fuel_s_per_lap == pytest.approx(-0.05)
    assert fitted.fuel_source == "priors"


def test_clean_laps_leave_out_lap_one_pit_laps_and_neutralisations() -> None:
    with_vsc = race(vsc=(20, 21))

    laps = model.clean_laps(with_vsc)

    assert all(lap.lap > 1 and not lap.pit_in and not lap.pit_out for lap in laps)
    assert not {20, 21, 22} & {lap.lap for lap in laps}  # VSC laps and the restart lap
    held_out = model.clean_laps(with_vsc, exclude=frozenset({(1, 1)}))
    assert not [lap for lap in held_out if lap.driver == 1 and lap.stint == 1]


def test_lap_time_errors_name_the_problem() -> None:
    fitted = model.fit(race())

    with pytest.raises(ModelError, match="too few clean laps"):
        fitted.lap_time(99, "SOFT", 0, 1)
    with pytest.raises(ModelError, match="No parameters for WET"):
        fitted.lap_time(1, "WET", 0, 1)


def test_priors_from_models_and_merging() -> None:
    fits = [model.fit(race(seed=s)) for s in (1, 2, 3)]

    priors = CompoundPriors.from_models(fits, source="three races")
    merged = CompoundPriors(params={"SOFT": (-1.0, 0.1)}, fuel_s_per_lap=None, source="circuit").merged_with(
        priors
    )

    assert priors.params["SOFT"][0] == pytest.approx(TRUTH_OFFSET["SOFT"], abs=0.05)
    assert priors.fuel_s_per_lap == pytest.approx(TRUTH_FUEL, abs=0.003)
    assert merged.params["SOFT"] == (-1.0, 0.1)
    assert merged.params["HARD"] == priors.params["HARD"]
    assert merged.fuel_s_per_lap == priors.fuel_s_per_lap
    assert merged.source == "circuit, then three races"
    assert model.NO_PRIORS.merged_with(priors) is priors


def test_driver_with_few_laps_is_not_modelled() -> None:
    drivers = default_drivers()
    drivers.append(Spec(50, "DNF", 92, [("SOFT", 5, 0)], status="DNF"))
    spec = RaceSpec(drivers=drivers)
    built = build(spec)
    # the retired driver only has laps 1 to 5
    short = replace(built, laps=tuple(lap for lap in built.laps if lap.driver != 50 or lap.lap <= 5))

    assert 50 not in model.fit(short).pace_s
