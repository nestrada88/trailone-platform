"""B8: every point of every track and segment is validated, on every endpoint."""

from __future__ import annotations

import pytest
from app.main import app
from fastapi.testclient import TestClient


def pt(lat: float, ele: float | None = 100.0) -> str:
    e = '' if ele is None else f'<ele>{ele}</ele>'
    return f'<trkpt lat="{lat:.6f}" lon="-86.000000">{e}</trkpt>'


def gpx(*tracks: list[list[str]]) -> bytes:
    body = ''.join(
        '<trk>' + ''.join('<trkseg>' + ''.join(seg) + '</trkseg>' for seg in trk) + '</trk>'
        for trk in tracks
    )
    return f'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">{body}</gpx>'.encode()


def post(path: str, content: bytes):
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    return TestClient(app).post(path, files={'file': ('t.gpx', content)}, data=data)


GOOD = [pt(12.0), pt(12.01), pt(12.02)]
ENDPOINTS = ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints']


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize(
    'content, point_index',
    [
        (gpx([GOOD, [pt(12.1), pt(12.2, 99999)]]), 4),  # second segment
        (gpx([GOOD], [[pt(13.0, -5000), pt(13.1)]]), 3),  # second track
        (gpx([[pt(12.0, 9000.5), pt(12.01)]]), 0),  # first segment, now also on /analyze
    ],
    ids=['second-segment', 'second-track', 'first-segment'],
)
def test_unrealistic_elevation_anywhere_is_refused(path, content, point_index):
    response = post(path, content)
    assert response.status_code == 400
    assert response.json()['detail'].startswith(f'Unrealistic elevation at point {point_index}:')


@pytest.mark.parametrize('path', ENDPOINTS)
def test_boundary_elevations_accepted(path):
    assert post(path, gpx([[pt(12.0, -1000), pt(12.01, 9000)]])).status_code == 200


def test_single_point_first_segment_with_usable_second_segment():
    response = post('/v1/gpx/generate-waypoints', gpx([[pt(12.0)], [pt(12.1), pt(12.11), pt(12.12)]]))
    assert response.status_code == 200, response.text


def test_no_segment_with_two_points_is_refused():
    response = post('/v1/gpx/generate-waypoints', gpx([[pt(12.0)], [pt(12.1)]]))
    assert response.status_code == 400
    assert response.json()['detail'] == 'GPX track must contain at least two points in one segment.'
