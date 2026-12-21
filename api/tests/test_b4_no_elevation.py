"""B4: a track without elevation data is accepted.

/analyze returns elevation_statistics: null; generation works and omits the
highest/lowest markers, which need an elevation.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import gpxpy.gpx
import pytest
from app.core.exceptions import GPXProcessingError
from app.main import app
from app.services.gpx_processing import generate_waypoints
from fastapi.testclient import TestClient

GPX11 = '{http://www.topografix.com/GPX/1/1}'


def gpx(with_elevation: bool) -> bytes:
    points = ''.join(
        f'<trkpt lat="{12 + i * 0.001:.6f}" lon="-86.000000">'
        + (f'<ele>{100 + i}</ele>' if with_elevation else '')
        + '</trkpt>'
        for i in range(30)
    )
    return (
        '<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
        f'<trk><trkseg>{points}</trkseg></trk></gpx>'
    ).encode()


@pytest.mark.parametrize('path', ['/v1/gpx/analyze', '/v1/gpx/elevation'])
def test_analyze_without_elevation(path):
    response = TestClient(app).post(path, files={'file': ('t.gpx', gpx(False))})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['elevation_statistics'] is None
    assert body['total_points'] == 30


def test_analyze_with_elevation_unchanged():
    response = TestClient(app).post('/v1/gpx/analyze', files={'file': ('t.gpx', gpx(True))})
    assert response.json()['elevation_statistics']['max_elevation'] == 129.0


def test_generate_without_elevation_omits_highest_and_lowest():
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', gpx(False))},
        data={'trail_prefix': 'ABC', 'step_size': '1'},
    )
    assert response.status_code == 200, response.text
    root = ET.fromstring(response.content)
    names = [w.findtext(f'{GPX11}name') for w in root.findall(f'{GPX11}wpt')]
    assert sorted(names) == ['ABC_HLF', 'ABC_KM01', 'ABC_KM02', 'ABC_KM03', 'ABC_TE', 'ABC_TH']  # about 3.2 km
    assert int(response.headers['X-Waypoints-Generated']) == len(names) == 6
    assert all(w.find(f'{GPX11}ele') is None for w in root.findall(f'{GPX11}wpt'))


def test_waypoint_cap_counts_only_markers_that_will_exist():
    points = [gpxpy.gpx.GPXTrackPoint(12 + i * 0.001, -86.0) for i in range(30)]  # about 3.2 km
    waypoints = generate_waypoints(points, 'ABC', 1.0, distance_method='geodesic', max_waypoints=6)
    assert len(waypoints) == 6  # TH, KM01-03, HLF, TE; no HGH/LWT
    with pytest.raises(GPXProcessingError, match='would generate 6 waypoints; the maximum is 5'):
        generate_waypoints(points, 'ABC', 1.0, distance_method='geodesic', max_waypoints=5)
