"""E3: distance totals are the same on every Python version (sum() of floats changed in 3.12)."""

from __future__ import annotations

import battery
import pytest

from app.services import gpx_processing as gp


def test_running_total_is_plain_left_to_right_addition():
    assert gp.running_total([0.1] * 10) == 0.9999999999999999  # sum() gives 1.0 from Python 3.12
    assert gp.running_total([]) == 0.0


@pytest.mark.parametrize('case', [battery.case_exact_multiple(), battery.case_gaps(), battery.random_track(3)])
@pytest.mark.parametrize('method', ['geodesic', 'haversine'])
def test_total_is_the_distance_the_markers_are_placed_with(case, method):
    parsed = gp.parse_gpx_file(gp.parse_gpx_bytes(case))
    segments = parsed['segment_points']
    walked = 0.0
    for a, b in gp.segment_pairs(segments):
        walked += gp.calculate_3d_distance(a, b, method)[0]
    report: dict = {}
    gp.generate_waypoints(parsed['points'], 'ABC', 1, method, segments, report=report)
    assert gp.measure_track(segments, method, parsed['total_points'])['total_distance_m'] == walked
    assert report['total_distance_m'] == walked
