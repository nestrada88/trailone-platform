"""B11: /elevation duplicates /analyze; it stays available but is marked deprecated."""

from __future__ import annotations

from app.main import app
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
    b'</trkseg></trk></gpx>'
)


def test_openapi_marks_elevation_deprecated_only():
    paths = TestClient(app).get('/openapi.json').json()['paths']
    assert paths['/v1/gpx/elevation']['post'].get('deprecated') is True
    assert 'deprecated' not in paths['/v1/gpx/analyze']['post']
    assert 'Use /v1/gpx/analyze' in paths['/v1/gpx/elevation']['post']['description']


def test_elevation_still_answers_like_analyze():
    client = TestClient(app)
    a = client.post('/v1/gpx/analyze', files={'file': ('t.gpx', GPX)})
    e = client.post('/v1/gpx/elevation', files={'file': ('t.gpx', GPX)})
    assert e.status_code == 200 and e.json() == a.json()
