"""B10: every file endpoint applies the same '.gpx' extension rule."""

from __future__ import annotations

import pytest
from app.main import app
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
    b'</trkseg></trk></gpx>'
)
ENDPOINTS = ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints']


def post(path: str, name: str):
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    return TestClient(app).post(path, files={'file': (name, GPX)}, data=data)


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize('name', ['track.txt', 'track.gpx.xml', 'track'])
def test_other_extensions_refused_everywhere(path, name):
    response = post(path, name)
    assert response.status_code == 400
    assert response.json() == {'detail': "Uploaded file must use the '.gpx' extension."}


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize('name', ['track.gpx', 'TRACK.GPX', 'Volcán.Gpx'])
def test_gpx_extension_accepted_in_any_case(path, name):
    assert post(path, name).status_code == 200
