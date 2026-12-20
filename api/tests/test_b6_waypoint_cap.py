"""B6: the number of generated waypoints is capped before any is created."""

from __future__ import annotations

import gpxpy.gpx
import pytest
from app.core.config import get_settings
from app.core.exceptions import GPXProcessingError
from app.main import app
from app.services.gpx_processing import generate_waypoints
from fastapi.testclient import TestClient

FIXED_MARKERS = 5  # trail head, halfway, trail end, highest, lowest


def line_points(n: int) -> list:
    return [gpxpy.gpx.GPXTrackPoint(12 + i * 0.001, -86.0, elevation=100 + i) for i in range(n)]


def line_gpx(n: int) -> bytes:
    points = ''.join(
        f'<trkpt lat="{12 + i * 0.001:.6f}" lon="-86.000000"><ele>{100 + i}</ele></trkpt>'
        for i in range(n)
    )
    return (
        '<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
        f'<trk><trkseg>{points}</trkseg></trk></gpx>'
    ).encode()


def test_default_cap():
    assert get_settings().max_generated_waypoints == 5000


def test_tiny_step_is_refused_before_generation():
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', line_gpx(1000), 'application/gpx+xml')},
        data={'trail_prefix': 'ABC', 'step_size': '0.001'},
    )
    assert response.status_code == 400
    detail = response.json()['detail']
    assert 'maximum is 5000' in detail and 'step size of at least' in detail


def test_cap_boundary():
    points = line_points(101)  # 100 steps of about 110.6 m (geodesic): about 11.06 km
    at_cap = generate_waypoints(points, 'ABC', 1.0, distance_method='geodesic', max_waypoints=11 + FIXED_MARKERS)
    assert len(at_cap) == 11 + FIXED_MARKERS
    with pytest.raises(GPXProcessingError, match='would generate 16 waypoints; the maximum is 15'):
        generate_waypoints(points, 'ABC', 1.0, distance_method='geodesic', max_waypoints=15)


def test_normal_request_unaffected():
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', line_gpx(1000), 'application/gpx+xml')},
        data={'trail_prefix': 'ABC', 'step_size': '0.1'},
    )
    assert response.status_code == 200, response.text
    assert int(response.headers['X-Waypoints-Generated']) == 1105 + FIXED_MARKERS  # 999 steps of about 110.6 m (geodesic at 12 deg N)
