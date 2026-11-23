from __future__ import annotations

import pytest

from f1_alltime.timeline import Timeline, TimelineSettings, smootherstep


def snapshots():
    return [
        {
            "season": 2000,
            "rankings": [
                {"driver_id": "alpha", "rank": 1, "cumulative_points": 25},
                {"driver_id": "bravo", "rank": 2, "cumulative_points": 18},
            ],
        },
        {
            "season": 2001,
            "rankings": [
                {"driver_id": "bravo", "rank": 1, "cumulative_points": 43},
                {"driver_id": "alpha", "rank": 2, "cumulative_points": 35},
                {"driver_id": "charlie", "rank": 3, "cumulative_points": 15},
            ],
        },
    ]


def settings(**changes):
    values = dict(
        fps=10,
        visible_drivers=2,
        overscan=1,
        intro_seconds=1,
        settle_seconds=1,
        transition_seconds=2,
        final_hold_seconds=1,
        fade_seconds=1,
    )
    values.update(changes)
    return TimelineSettings(**values)


def test_timeline_is_exact_at_transition_endpoints_and_overtakes_continuously():
    timeline = Timeline(snapshots(), settings())

    start = timeline.state_at(2)
    middle = timeline.state_at(3)
    end = timeline.state_at(4)
    by_id = lambda state: {row.driver_id: row for row in state.drivers}

    assert by_id(start)["alpha"].rank == 1
    assert by_id(middle)["alpha"].rank == pytest.approx(1.5)
    assert by_id(middle)["bravo"].rank == pytest.approx(1.5)
    assert by_id(end)["alpha"].rank == 2
    assert by_id(end)["bravo"].points == 43
    assert end.season == 2000
    assert end.next_season == 2001


def test_timeline_frame_count_is_deterministic_and_fade_finishes_near_black():
    timeline = Timeline(snapshots(), settings())

    assert timeline.duration == 6
    assert timeline.frame_count == 60
    frames = list(timeline.frames())
    assert len(frames) == 60
    assert frames[-1].phase == "fade"
    assert frames[-1].fade == 1


def test_preview_fade_and_alpha_stay_bounded_after_many_seasons():
    historical_snapshots = [
        {
            "season": season,
            "rankings": [
                {"driver_id": "alpha", "rank": 1, "cumulative_points": season - 1949}
            ],
        }
        for season in range(1950, 2027)
    ]
    timeline = Timeline(
        historical_snapshots,
        settings(
            fps=30,
            intro_seconds=0.5,
            settle_seconds=0.15,
            transition_seconds=0.45,
            final_hold_seconds=1.5,
            fade_seconds=0.3,
        ),
    )

    for frame in timeline.frames():
        assert 0.0 <= frame.fade <= 1.0
        assert 0.0 <= 1.0 - frame.fade <= 1.0
        for driver in frame.drivers:
            assert 0.0 <= driver.opacity <= 1.0
            assert 0.0 <= driver.opacity * (1.0 - frame.fade) <= 1.0


def test_smootherstep_is_monotonic_and_bounded():
    values = [smootherstep(index / 20) for index in range(21)]
    endpoint_values = [smootherstep(1 - 10 ** -power) for power in range(1, 18)]

    assert values[0] == 0
    assert values[-1] == 1
    assert all(0 <= value <= 1 for value in values + endpoint_values)
    assert values == sorted(values)


@pytest.mark.parametrize("visible", [0, -1])
def test_visible_driver_count_must_be_positive(visible):
    with pytest.raises(ValueError, match="visible driver count"):
        settings(visible_drivers=visible)


def test_duplicate_or_non_contiguous_rank_is_rejected():
    invalid = [{"season": 2000, "rankings": [{"driver_id": "a", "rank": 2, "cumulative_points": 1}]}]

    with pytest.raises(ValueError, match="contiguous"):
        Timeline(invalid, settings())
