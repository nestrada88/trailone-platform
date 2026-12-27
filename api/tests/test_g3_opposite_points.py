"""G3: points on opposite sides of the Earth. Rounding could make their haversine just
above 1, and the square root of a negative number then failed the request with HTTP 500."""

from __future__ import annotations

import math
import random

import battery
import pytest
from app.core.exceptions import GPXProcessingError
from app.main import app
from app.services.gpx_processing import calculate_3d_distance, intermediate_position
from fastapi.testclient import TestClient
from gpxpy.gpx import GPXTrackPoint

HALF_TURN_M = math.pi * battery.EARTH_RADIUS_M
OPPOSITE = [(86.9738, -73.2269), (-86.9738, 106.7731)]


def distance(a, b) -> float:
    return calculate_3d_distance(GPXTrackPoint(*a), GPXTrackPoint(*b), 'haversine')[0]


def test_every_opposite_pair_is_half_a_turn_apart():
    rnd = random.Random(1)
    pairs = [OPPOSITE]
    for _ in range(4000):
        lat, lon = round(rnd.uniform(-90, 90), 4), round(rnd.uniform(-180, 0), 4)
        pairs.append([(lat, lon), (-lat, lon + 180)])
    for a, b in pairs:
        assert distance(a, b) == pytest.approx(HALF_TURN_M, abs=0.2), (a, b)


def test_distance_endpoint_answers():
    points = [{'latitude': lat, 'longitude': lon} for lat, lon in OPPOSITE]
    response = TestClient(app).post(
        '/v1/gpx/distance', json={'point1': points[0], 'point2': points[1], 'distance_method': 'haversine'}
    )
    assert response.status_code == 200, response.text
    assert response.json()['distance_m'] == pytest.approx(HALF_TURN_M, abs=0.2)


@pytest.mark.parametrize('method, status', [('geodesic', 200), ('auto', 200), ('haversine', 400)])
def test_file_with_opposite_points(method, status):
    client = TestClient(app)
    content = battery.gpx([[[battery.trkpt(*point) for point in OPPOSITE]]])
    assert client.post('/v1/gpx/analyze', files={'file': ('t.gpx', content)}).status_code == 200
    response = client.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', content)},
        data={'trail_prefix': 'ABC', 'step_size': '100', 'distance_method': method},
    )
    assert response.status_code == status, response.text
    if status == 400:
        assert "Use the 'geodesic' distance method." in response.json()['detail']


def test_markers_near_the_opposite_point_are_exact_or_refused():
    rnd = random.Random(2)
    refused = 0
    for offset in (0.1, 0.01, 0.006, 0.005, 0.0001, 0.0):
        for _ in range(300):
            lat, lon = rnd.uniform(-89, 89), rnd.uniform(-180, 0)
            a, b = (lat, lon), (-lat + offset, lon + 180)
            fraction, length = rnd.random(), distance(a, b)
            try:
                marker = intermediate_position(*a, *b, fraction, 'haversine')
            except GPXProcessingError:
                refused += 1
                assert offset < 0.006
                continue
            assert distance(a, marker) == pytest.approx(fraction * length, abs=0.5)
            assert distance(marker, b) == pytest.approx((1 - fraction) * length, abs=0.5)
    assert refused == 3 * 300
