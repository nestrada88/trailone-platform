"""N1: a non-finite step size is refused with a clear validation message."""

from __future__ import annotations

import pytest
from app.main import app
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
    b'</trkseg></trk></gpx>'
)


@pytest.mark.parametrize('value', ['nan', 'NaN', '-nan'])
def test_nan_step_is_refused(value):
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', GPX)},
        data={'trail_prefix': 'ABC', 'step_size': value},
    )
    assert response.status_code == 400
    assert response.json() == {'detail': 'Step size must be a finite number.'}


@pytest.mark.parametrize('value', ['inf', '-inf'])
def test_infinite_step_is_refused(value):
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', GPX)},
        data={'trail_prefix': 'ABC', 'step_size': value},
    )
    assert response.status_code == 400
    assert response.json() == {'detail': 'Step size must be a finite number.'}
