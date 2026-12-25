"""B21: numbers only Python reads as numbers are refused, and so are elevations that
/distance cannot square.

float() reads '1_0' as 10, so a coordinate or elevation written that way was used and
exported as 10. An elevation of 1e200 made /distance answer 500.
"""

from __future__ import annotations

import pytest
from app.main import app
from fastapi.testclient import TestClient

FIELDS = ['ele', 'magvar', 'geoidheight', 'sat', 'hdop', 'vdop', 'pdop', 'ageofdgpsdata', 'dgpsid']
NOT_PLAIN = ['1_0', '\u0663', '\uff11']  # 10, Arabic-Indic three, full-width one


def post(path: str, content: str, **fields):
    data = {'trail_prefix': 'ABC', 'step_size': '1', **fields} if 'generate' in path else None
    client = TestClient(app, raise_server_exceptions=False)
    return client.post(path, files={'file': ('t.gpx', content.encode())}, data=data)


def gpx(point: str = '', lat: str = '12.01', lon: str = '-86', line: str = '', kind: str = 'trkpt', version='1.1') -> str:
    ns = f'http://www.topografix.com/GPX/{version.replace(".", "/")}'
    target = f'<{kind} lat="{lat}" lon="{lon}">{point}</{kind}>'
    return (
        f'<gpx version="{version}" creator="t" xmlns="{ns}">{target if kind == "wpt" else ""}'
        f'<rte>{line}{target if kind == "rtept" else ""}</rte><trk>{line}<trkseg>'
        f'<trkpt lat="12" lon="-86"/><trkpt lat="12.02" lon="-86"/>{target if kind == "trkpt" else ""}'
        '</trkseg></trk></gpx>'
    )


@pytest.mark.parametrize('value', NOT_PLAIN)
@pytest.mark.parametrize('kind', ['wpt', 'rtept', 'trkpt'])
def test_file_numbers_must_be_plain(kind, value):
    contents = [gpx(f'<{field}>{value}</{field}>', kind=kind) for field in FIELDS]
    contents += [gpx(lat=value, kind=kind), gpx(lon=value, kind=kind), gpx(line=f'<number>{value}</number>')]
    contents.append(gpx(f'<ele>{value}</ele>', kind=kind, version='1.0'))
    for content in contents:
        for path in ('/v1/gpx/analyze', '/v1/gpx/generate-waypoints'):
            response = post(path, content)
            assert response.status_code == 400, (content, response.text)
            assert f'not a number: {value!r}' in response.json()['detail']


@pytest.mark.parametrize('value, expected', [('10', 10), (' 10.5\n', 10.5), ('+1.5', 1.5), ('-.5', -0.5), ('1e2', 100)])
def test_ordinary_numbers_are_still_read(value, expected):
    response = post('/v1/gpx/analyze', gpx(f'<ele>{value}</ele>'))
    assert response.status_code == 200, response.text
    assert response.json()['end_point']['elevation'] == expected


def test_step_size_must_be_plain():
    assert post('/v1/gpx/generate-waypoints', gpx(), step_size='1_0').status_code == 422
    assert post('/v1/gpx/generate-waypoints', gpx(), step_size='0.5').status_code == 200


def distance(**changes):
    body = {'point1': {'latitude': 1, 'longitude': 1, 'elevation': 0}, 'point2': {'latitude': 1, 'longitude': 1}}
    body['point2'].update({k: v for k, v in changes.items() if k != 'dataset_size'})
    body.update({k: v for k, v in changes.items() if k == 'dataset_size'})
    return TestClient(app, raise_server_exceptions=False).post('/v1/gpx/distance', json=body)


@pytest.mark.parametrize('changes', [
    {'latitude': '1_0'}, {'longitude': '1_0'}, {'elevation': '1_0'}, {'dataset_size': '1_0'},
    {'elevation': 1e200}, {'elevation': -1e200}, {'elevation': 9000.1}, {'elevation': -1000.1},
])
def test_distance_refuses(changes):
    response = distance(**changes)
    assert response.status_code == 422, response.text
    assert response.json()['detail'][0]['loc'][-1] == next(iter(changes))


@pytest.mark.parametrize('elevation, metres', [(9000, 9000), (-1000, 1000), ('12.5', 12.5), (None, 0)])
def test_distance_accepts_the_range_of_a_file(elevation, metres):
    response = distance(elevation=elevation)
    assert response.status_code == 200, response.text
    assert response.json()['distance_m'] == metres
