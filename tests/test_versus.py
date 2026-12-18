from pitwall_mcp.domain.models import DriverSummary
from pitwall_mcp.services.f1_data import versus


def summary(driver: str, **values: object) -> DriverSummary:
    base: dict[str, object] = {
        "driver_number": 1,
        "driver": driver,
        "name": driver,
        "status": "finished",
        "laps": 62,
        "clean_laps": 55,
        "pit_stops": 1,
        "strategy": "SOFT 1-32, MEDIUM 33-62",
    }
    return DriverSummary.model_validate(base | values)


def test_gaps_are_this_driver_minus_the_reference_rounded() -> None:
    ver = summary("VER", median_clean_lap_s=97.29, best_lap_s=96.201, total_pit_lane_s=23.698,
                  finish_position=1, grid_position=1)  # fmt: skip
    lec = summary("LEC", median_clean_lap_s=97.22, best_lap_s=95.202, total_pit_lane_s=48.75,
                  finish_position=2, grid_position=2)  # fmt: skip

    gaps = versus(lec, ver)

    assert gaps.driver == "VER"
    assert gaps.median_clean_lap_delta_s == -0.07  # not -0.07000000000000739
    assert gaps.best_lap_delta_s == -0.999
    assert gaps.total_pit_lane_delta_s == 25.052
    assert (gaps.finish_position_delta, gaps.grid_position_delta) == (1, 1)


def test_missing_figures_give_no_gap() -> None:
    gaps = versus(summary("LEC", median_clean_lap_s=97.22), summary("VER"))

    assert gaps.median_clean_lap_delta_s is None
    assert gaps.finish_position_delta is None
