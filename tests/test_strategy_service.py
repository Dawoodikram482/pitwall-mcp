"""The strategy model on real data: the fixture's Singapore (dry) and São Paulo (wet) races."""

from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from pitwall_mcp.domain.errors import InvalidRequestError, NoDataError, NotFoundError
from pitwall_mcp.services.f1_data import F1Data
from pitwall_mcp.services.strategy import Strategy
from pitwall_mcp.strategy import backtest
from pitwall_mcp.strategy.simulate import StintPlan

pytestmark = pytest.mark.postgres

SINGAPORE = 11388
SAO_PAULO = 11412


@pytest.fixture
def strategy(f1: F1Data) -> Strategy:
    return Strategy(f1)


def test_race_data_is_complete(f1: F1Data) -> None:
    race = f1.race_data(SINGAPORE)

    assert (race.event, race.total_laps, race.circuit_key) == ("Singapore Grand Prix", 62, race.circuit_key)
    assert len(race.laps) == 1240
    assert len(race.stints) == 47
    assert [(n.kind, n.start_lap, n.end_lap) for n in race.neutralisations] == [
        ("VSC", 8, 9),
        ("VSC", 39, 40),
    ]
    assert race.race_time(16) - race.race_time(3) == pytest.approx(7.3, abs=0.1)  # type: ignore[operator]
    assert race.lap(3, 33).gap_to_leader_s == 0.0  # type: ignore[union-attr]


def test_race_data_refuses_sessions_that_are_not_races(f1: F1Data, engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sessions"
                " (session_key, meeting_key, session_type, session_name, date_start, load_status)"
                " SELECT 2, meeting_key, 'Qualifying', 'Qualifying', date_start, 'loaded'"
                " FROM sessions WHERE session_key = 11388"
            )
        )
    try:
        with pytest.raises(InvalidRequestError, match="needs a Race or Sprint session"):
            f1.race_data(2)
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM sessions WHERE session_key = 2"))
    with pytest.raises(NotFoundError):
        f1.race_data(999)


def test_singapore_leclerc_on_a_one_stop(strategy: Strategy) -> None:
    comparison = strategy.simulate(SINGAPORE, "lec", [StintPlan("SOFT", 28), StintPlan("MEDIUM", 34)])

    assert 0 < comparison.delta_s < 5  # the real two-stop with the VSC stop was quicker
    assert comparison.estimated_position == 2
    assert abs(comparison.model_error_s or 99) < 5
    stops = comparison.actual.stops
    assert [(s.lap, s.condition) for s in stops] == [(24, "green"), (39, "VSC, as in the race")]


def test_the_model_and_pit_loss_of_singapore(strategy: Strategy) -> None:
    fitted = strategy.model(SINGAPORE)
    loss = strategy.pit_loss(SINGAPORE)

    assert fitted.fitted("SOFT")
    assert fitted.fitted("MEDIUM")
    assert not fitted.fitted("HARD")  # nobody raced the hard: it comes from the priors
    assert -0.1 < fitted.fuel_s_per_lap < 0
    assert loss.green_s == pytest.approx(24.2, abs=0.5)
    assert loss.vsc_s is not None
    assert loss.green_s is not None
    assert loss.vsc_s < loss.green_s
    assert strategy.model(SINGAPORE) is fitted  # cached


def test_a_wet_race_and_bad_input_are_refused(strategy: Strategy) -> None:
    with pytest.raises(NoDataError, match="intermediates or wets"):
        strategy.model(SAO_PAULO)
    with pytest.raises(InvalidRequestError, match=r"No driver 'XYZ' in session 11388\. Drivers: NOR \(1\)"):
        strategy.simulate(SINGAPORE, "XYZ", [StintPlan("SOFT", 62)])
    with pytest.raises(InvalidRequestError, match="add up to 30 laps; the race was 62 laps"):
        strategy.simulate(SINGAPORE, "VER", [StintPlan("SOFT", 30)])


def test_the_backtest_command(database_url: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATABASE_URL", database_url)
    priors_file = tmp_path / "priors.json"
    monkeypatch.setattr(backtest, "PRIORS_FILE", priors_file)
    report, details = tmp_path / "backtest.md", tmp_path / "backtest.json"

    assert (
        backtest.main(
            ["--from-year", "2026", "--output", str(report), "--json", str(details), "--write-priors"]
        )
        == 0
    )

    text_ = report.read_text(encoding="utf-8")
    assert "2026 Singapore Grand Prix" in text_
    assert "not modelled: 2026 São Paulo Grand Prix was run on intermediates" in text_
    assert "## Not loaded" in text_  # the fixture has laps for two races only
    assert "Session 11234 has no laps loaded." in text_
    assert priors_file.exists()
    assert details.exists()
