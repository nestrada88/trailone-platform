"""B5: a point without elevation is not 0 m."""

from __future__ import annotations

import gpxpy.gpx
from app.services.gpx_processing import generate_waypoints


def track(elevations: list) -> list:
    return [
        gpxpy.gpx.GPXTrackPoint(12 + i * 0.001, -86.0, elevation=e)
        for i, e in enumerate(elevations)
    ]


def by_name(waypoints, suffix: str):
    return next(w for w in waypoints if w.name.endswith(suffix))


def test_highest_and_lowest_ignore_points_without_elevation():
    elevations = [100 + i for i in range(10)]
    elevations[5] = None
    waypoints = generate_waypoints(track(elevations), 'ABC', 1.0)
    assert by_name(waypoints, '_LWT').elevation == 100
    assert by_name(waypoints, '_HGH').elevation == 109


def test_start_without_elevation_is_not_lowest():
    waypoints = generate_waypoints(track([None, 300, 250, 400]), 'ABC', 1.0)
    assert by_name(waypoints, '_LWT').elevation == 250
    assert by_name(waypoints, '_HGH').elevation == 400


def test_below_sea_level():
    waypoints = generate_waypoints(track([-400, -420, None, -390, -410]), 'ABC', 1.0)
    assert by_name(waypoints, '_LWT').elevation == -420
    assert by_name(waypoints, '_HGH').elevation == -390


def test_interpolated_marker_next_to_missing_elevation_has_none():
    # 20 points about 110.6 m apart; KM01 falls between points 9 and 10.
    elevations = [500.0] * 20
    elevations[10] = None
    marker = by_name(generate_waypoints(track(elevations), 'ABC', 1.0), '_KM01')
    assert marker.elevation is None  # previously interpolated toward 0 m


def test_interpolation_unchanged_when_both_elevations_present():
    elevations = [100.0 + 10 * i for i in range(20)]
    marker = by_name(generate_waypoints(track(elevations), 'ABC', 1.0), '_KM01')
    assert 190.0 < marker.elevation < 200.0
