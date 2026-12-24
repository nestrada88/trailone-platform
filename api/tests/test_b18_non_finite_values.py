"""B18: 'nan', 'inf' and numbers too large for a float are not numbers in GPX.

GPX 1.1 types these fields as xsd:decimal, which has no NaN or infinity, but Python's
float() reads both, so they were accepted and written to the output.
"""

from __future__ import annotations

import pytest
from app.main import app
from fastapi.testclient import TestClient

ENDPOINTS = ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints']
FIELDS = ['ele', 'magvar', 'geoidheight', 'hdop', 'vdop', 'pdop', 'ageofdgpsdata']
KINDS = {'wpt': 'waypoint 0', 'rtept': 'route point 0', 'trkpt': 'point 1'}


def gpx(kind: str, field: str, value: str, version: str = '1.1') -> bytes:
    child = {k: f'<{field}>{value}</{field}>' if k == kind else '' for k in KINDS}
    ns = f'http://www.topografix.com/GPX/{version.replace(".", "/")}'
    return (
        f'<gpx version="{version}" creator="t" xmlns="{ns}">'
        f'<wpt lat="5" lon="1">{child["wpt"]}</wpt>'
        f'<rte><rtept lat="5" lon="1">{child["rtept"]}</rtept></rte>'
        '<trk><trkseg><trkpt lat="12" lon="-86"/>'
        f'<trkpt lat="12.01" lon="-86">{child["trkpt"]}</trkpt></trkseg></trk></gpx>'
    ).encode()


def post(path: str, content: bytes):
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    return TestClient(app).post(path, files={'file': ('t.gpx', content)}, data=data)


@pytest.mark.parametrize('version', ['1.0', '1.1'])
@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('value', ['nan', 'NaN', 'inf', '-inf', '1e400'])
def test_non_finite_values_are_refused(version, kind, field, value):
    response = post('/v1/gpx/generate-waypoints', gpx(kind, field, value, version))
    assert response.status_code == 400, response.text
    detail = response.json()['detail']
    if (kind, field) == ('trkpt', 'ele'):  # already refused by the elevation range
        assert detail.startswith('Unrealistic elevation at point 1: ')
    else:
        assert detail.startswith(f'Invalid <{field}> at {KINDS[kind]}: ')


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize('kind', KINDS)
def test_every_file_endpoint_refuses_them(path, kind):
    assert post(path, gpx(kind, 'geoidheight', 'nan')).status_code == 400


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('value', ['0', '-0.5', '12.25'])
def test_ordinary_values_are_kept(kind, field, value):
    response = post('/v1/gpx/generate-waypoints', gpx(kind, field, value))
    assert response.status_code == 200, response.text
    assert f'<{field}>{float(value)}</{field}>' in response.text


def test_waypoint_elevation_has_no_plausibility_range():
    """Only track points are limited to -1000..9000 m: they alone are measured."""
    assert post('/v1/gpx/generate-waypoints', gpx('wpt', 'ele', '12000')).status_code == 200


@pytest.mark.parametrize('point', ['point1', 'point2'])
@pytest.mark.parametrize('field', ['latitude', 'longitude', 'elevation'])
@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-Infinity', '1e400', '"nan"'])
def test_distance_refuses_non_finite_values(point, field, value):
    """An elevation answered 200 with a null distance; a coordinate answered 500."""
    good = {'latitude': '1', 'longitude': '1', 'elevation': '1'}

    def as_json(values: dict) -> str:
        return '{' + ', '.join(f'"{k}": {v}' for k, v in values.items()) + '}'

    points = {name: as_json(good) for name in ('point1', 'point2')}
    points[point] = as_json({**good, field: value})
    body = f'{{"point1": {points["point1"]}, "point2": {points["point2"]}}}'
    response = TestClient(app, raise_server_exceptions=False).post(
        '/v1/gpx/distance', content=body, headers={'Content-Type': 'application/json'}
    )
    assert response.status_code == 422, response.text
    assert response.json()['detail'][0]['loc'] == ['body', point, field]


def test_ordinary_422_still_repeats_the_input():
    body = {'point1': {'latitude': 95, 'longitude': 1}, 'point2': {'latitude': 1, 'longitude': 1}}
    response = TestClient(app).post('/v1/gpx/distance', json=body)
    assert response.status_code == 422
    assert response.json()['detail'][0]['input'] == 95
