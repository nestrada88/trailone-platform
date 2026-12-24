"""B17: input the output cannot hold is refused on /analyze, not exported or refused later.

- Waypoints and route points are written to the output unchanged, so their coordinates
  must be valid WGS-84 degrees like those of track points.
- A track whose segments all have one point has no distance; both endpoints refuse it.
"""

from __future__ import annotations

import pytest
from app.main import app
from fastapi.testclient import TestClient

TRACK = '<trk><trkseg><trkpt lat="12" lon="-86"/><trkpt lat="12.01" lon="-86"/></trkseg></trk>'
ONE_POINT = '<trkseg><trkpt lat="12" lon="-86"/></trkseg>'
ENDPOINTS = ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints']


def gpx(body: str, version: str = '1.1') -> bytes:
    ns = f'http://www.topografix.com/GPX/{version.replace(".", "/")}'
    return f'<gpx version="{version}" creator="t" xmlns="{ns}">{body}</gpx>'.encode()


def waypoint(lat, lon) -> str:
    return f'<wpt lat="{lat}" lon="{lon}"/>'


def route_point(lat, lon) -> str:
    return f'<rte><rtept lat="1" lon="1"/></rte><rte><rtept lat="{lat}" lon="{lon}"/></rte>'


def post(path: str, content: bytes):
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    return TestClient(app).post(path, files={'file': ('t.gpx', content)}, data=data)


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize('version', ['1.0', '1.1'])
@pytest.mark.parametrize('element, where', [(waypoint, 'waypoint 0'), (route_point, 'route point 1')])
@pytest.mark.parametrize(
    'lat, lon, field',
    [
        ('95', '200', 'latitude'),
        ('-90.000001', '0', 'latitude'),
        ('nan', '0', 'latitude'),
        ('0', '180.000001', 'longitude'),
        ('0', '-200', 'longitude'),
        ('0', 'inf', 'longitude'),
    ],
)
def test_coordinates_outside_wgs84_are_refused(path, version, element, where, lat, lon, field):
    response = post(path, gpx(element(lat, lon) + TRACK, version))
    assert response.status_code == 400, response.text
    assert response.json()['detail'].startswith(f'Invalid {field} at {where}: ')


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize('element', [waypoint, route_point])
@pytest.mark.parametrize('lat, lon', [('90', '180'), ('-90', '-180'), ('0', '0')])
def test_boundary_coordinates_are_accepted(path, element, lat, lon):
    response = post(path, gpx(element(lat, lon) + TRACK))
    assert response.status_code == 200, response.text


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize(
    'body',
    [f'<trk>{ONE_POINT}{ONE_POINT}</trk>', f'<trk>{ONE_POINT}</trk><trk>{ONE_POINT}</trk>'],
    ids=['one-track', 'two-tracks'],
)
def test_only_one_point_segments_are_refused_by_every_endpoint(path, body):
    response = post(path, gpx(body))
    assert response.status_code == 400
    assert response.json()['detail'] == 'GPX track must contain at least two points in one segment.'


@pytest.mark.parametrize('path', ENDPOINTS)
def test_one_point_segment_beside_a_usable_one_is_accepted(path):
    response = post(path, gpx(f'<trk>{ONE_POINT}</trk>{TRACK}'))
    assert response.status_code == 200, response.text
