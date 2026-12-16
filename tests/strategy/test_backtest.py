"""The backtest runs on synthetic races, reports, and round-trips its priors file."""

from pathlib import Path

import pytest

from pitwall_mcp.strategy import backtest

from .factory import TRUTH_PIT_LOSS, RaceSpec, Spec, build, race


def races() -> list:  # type: ignore[type-arg]
    dry = [race(seed=s) for s in (1, 2, 3)]
    too_short = build(
        RaceSpec(drivers=[Spec(1, "D1", 90, [("SOFT", 5, 0), ("MEDIUM", 5, 0)])], total_laps=10)
    )
    return [*dry, too_short]


def test_backtest_summary_and_report() -> None:
    report = backtest.run(races())
    summary = backtest.summary(report)

    assert summary["races"] == 4
    assert summary["modelled"] == 3
    assert summary["lap_mae_model_s"] < 0.1 < summary["lap_mae_baseline_s"]
    assert summary["stints_model_better"] > summary["held_out_stints"] * 0.9
    assert abs(summary["replay_median_bias_s"]) < 2.0
    assert summary["pit_loss_circuits_compared"] == 3  # the synthetic races share a circuit

    text = backtest.render(report)
    assert text.startswith("# Strategy model backtest (2026)")
    assert "| Held-out stints |" in text
    assert "not modelled: Too few clean laps" in text
    assert "## Priors" in text


def test_priors_file_round_trips(tmp_path: Path) -> None:
    data = races()
    priors = backtest.derive_priors(data)
    loss = backtest.overall_pit_loss(data)
    path = tmp_path / "priors.json"
    path.write_text(backtest.priors_json(priors, loss), encoding="utf-8")

    loaded, loaded_loss = backtest.load_priors(path)

    assert loaded.source == priors.source
    assert loaded.params["SOFT"][0] == pytest.approx(priors.params["SOFT"][0], abs=1e-4)
    assert loaded_loss.green_s == pytest.approx(TRUTH_PIT_LOSS, abs=0.5)


def test_the_shipped_priors_load() -> None:
    priors, loss = backtest.load_priors()

    assert set(priors.params) == {"SOFT", "MEDIUM", "HARD"}
    assert priors.params["MEDIUM"][0] == 0.0
    assert loss.green_s is not None
    assert 15 < loss.green_s < 35
