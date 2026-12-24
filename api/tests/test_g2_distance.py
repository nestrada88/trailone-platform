"""G2: /v1/gpx/distance and the haversine branch, against closed-form values."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET

import pytest
from app.main import app
from app.services.gpx_processing import AUTO_METHOD_THRESHOLD, EARTH_RADIUS_M
from fastapi.testclient import TestClient

ARC_1_DEG_M = EARTH_RADIUS_M * math.pi / 180  # 1 degree of arc on the haversine sphere


def distance(p1: dict, p2: dict, **extra):
    return TestClient(app).post('/v1/gpx/distance', json={'point1': p1, 'point2': p2, **extra})


def test_haversine_one_degree_on_the_equator():
    body = distance({'latitude': 0, 'longitude': 0}, {'latitude': 0, 'longitude': 1}, distance_method='haversine').json()
    assert body == {
        'distance_m': round(ARC_1_DEG_M, 3),
        'distance_km': pytest.approx(ARC_1_DEG_M / 1000, abs=1e-6),
        'distance_method_used': 'haversine',
    }


def test_geodesic_matches_the_wgs84_reference():
    body = distance({'latitude': 0, 'longitude': 0}, {'latitude': 0, 'longitude': 1}, distance_method='geodesic').json()
    assert body['distance_m'] == pytest.approx(111319.491, abs=0.001)


def test_elevation_difference_makes_it_3d():
    body = distance(
        {'latitude': 0, 'longitude': 0, 'elevation': 0},
        {'latitude': 0, 'longitude': 1, 'elevation': 1000},
        distance_method='haversine',
    ).json()
    assert body['distance_m'] == pytest.approx(math.hypot(ARC_1_DEG_M, 1000), abs=0.001)


def test_antimeridian_takes_the_short_way():
    body = distance({'latitude': 12, 'longitude': 179.9}, {'latitude': 12, 'longitude': -179.9}, distance_method='haversine').json()
    expected = 2 * EARTH_RADIUS_M * math.asin(math.cos(math.radians(12)) * math.sin(math.radians(0.1)))
    assert body['distance_m'] == pytest.approx(expected, abs=0.01)  # about 21.75 km, not 39,000 km


@pytest.mark.parametrize(
    'dataset_size, method',
    [(None, 'geodesic'), (AUTO_METHOD_THRESHOLD, 'geodesic'), (AUTO_METHOD_THRESHOLD + 1, 'haversine')],
)
def test_auto_method_switches_above_the_threshold(dataset_size, method):
    extra = {'distance_method': 'auto'}
    if dataset_size is not None:
        extra['dataset_size'] = dataset_size
    body = distance({'latitude': 12, 'longitude': -86}, {'latitude': 12.01, 'longitude': -86}, **extra).json()
    assert body['distance_method_used'] == method


def test_zero_distance_and_invalid_input():
    assert distance({'latitude': 12, 'longitude': -86}, {'latitude': 12, 'longitude': -86}).json()['distance_m'] == 0.0
    assert distance({'latitude': 91, 'longitude': 0}, {'latitude': 0, 'longitude': 0}).status_code == 422
    assert distance({'latitude': 0, 'longitude': 0}, {'latitude': 0, 'longitude': 0}, distance_method='bogus').status_code == 422


def markers(method: str) -> list[str]:
    # 9 steps of 0.001 deg latitude at 12 N: 1.0008 km on the haversine sphere,
    # 0.9955 km on the WGS-84 ellipsoid, so KM001 exists only with haversine.
    points = ''.join(f'<trkpt lat="{12 + i * 0.001:.6f}" lon="-86"><ele>100</ele></trkpt>' for i in range(10))
    gpx = f'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>{points}</trkseg></trk></gpx>'
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', gpx.encode())},
        data={'trail_prefix': 'ABC', 'step_size': '1', 'distance_method': method},
    )
    assert response.status_code == 200, response.text
    ns = '{http://www.topografix.com/GPX/1/1}'
    return [w.findtext(f'{ns}name') for w in ET.fromstring(response.content).findall(f'{ns}wpt')]


def test_waypoint_generation_uses_the_requested_method():
    assert 'ABC_KM001' in markers('haversine')
    assert 'ABC_KM001' not in markers('geodesic')
