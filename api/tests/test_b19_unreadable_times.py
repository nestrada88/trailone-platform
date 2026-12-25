"""B19: a point time that cannot be read is refused, not dropped from the export.

gpxpy turns an unreadable <time> into None, so the point was exported without it, and a
time whose UTC value is outside the years 1 to 9999 made /analyze answer 500.
"""

from __future__ import annotations

import re

import pytest
from app.main import app
from fastapi.testclient import TestClient

ENDPOINTS = ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints']
KINDS = ['wpt', 'rtept', 'trkpt']


def gpx(kind: str, time: str, version: str = '1.1', metadata: str = '') -> bytes:
    child = {k: f'<time>{time}</time>' if k == kind else '' for k in KINDS}
    ns = f'http://www.topografix.com/GPX/{version.replace(".", "/")}'
    return (
        f'<gpx version="{version}" creator="t" xmlns="{ns}">{metadata}'
        f'<wpt lat="5" lon="1">{child["wpt"]}</wpt>'
        f'<rte><rtept lat="5" lon="1">{child["rtept"]}</rtept></rte>'
        '<trk><trkseg><trkpt lat="12" lon="-86"/>'
        f'<trkpt lat="12.01" lon="-86">{child["trkpt"]}</trkpt></trkseg></trk></gpx>'
    ).encode()


def post(path: str, content: bytes):
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    client = TestClient(app, raise_server_exceptions=False)
    return client.post(path, files={'file': ('t.gpx', content)}, data=data)


@pytest.mark.parametrize('version', ['1.0', '1.1'])
@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('time', [
    'garbage', '2026-01-31', '2026-13-01T00:00:00Z', '2026-06-30T23:59:60Z',
    '2026-01-31T08:30:00+99:00', '0001-01-01T00:00:00+05:00', '9999-12-31T23:59:59-05:00',
])
def test_unreadable_times_are_refused(version, kind, time):
    for path in ENDPOINTS:
        response = post(path, gpx(kind, time, version))
        assert response.status_code == 400, response.text
        detail = response.json()['detail']
        assert f'<time>... {time} (expected a date and time such as' in detail


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('time, written', [
    ('2026-01-31T08:30:00Z', '2026-01-31T08:30:00Z'),
    ('2026-01-31T08:30:00.25Z', '2026-01-31T08:30:00.250000Z'),
    ('2026-01-31T08:30:00-06:00', '2026-01-31T08:30:00-06:00'),
    ('2026-01-31T08:30:00', '2026-01-31T08:30:00'),
    ('\n  2026-01-31T08:30:00Z\n', '2026-01-31T08:30:00Z'),  # was dropped
    ('0001-01-01T00:00:00Z', '0001-01-01T00:00:00Z'),
])
def test_readable_times_survive_export(kind, time, written):
    assert post('/v1/gpx/analyze', gpx(kind, time)).status_code == 200
    response = post('/v1/gpx/generate-waypoints', gpx(kind, time))
    assert response.status_code == 200, response.text
    body = response.text.split('</metadata>', 1)[1]
    assert re.findall('<time>(.*?)</time>', body) == [written]


@pytest.mark.parametrize('path', ENDPOINTS)
def test_empty_time_is_no_time(path):
    assert post(path, gpx('trkpt', ' ')).status_code == 200


def test_metadata_time_is_not_checked():
    """The exporter replaces it with its own, so nothing is lost."""
    content = gpx('wpt', '2026-01-31T08:30:00Z', metadata='<metadata><time>garbage</time></metadata>')
    assert post('/v1/gpx/generate-waypoints', content).status_code == 200
