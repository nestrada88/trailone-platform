"""B12: GPX parsing runs in the thread pool, never on the event loop."""

from __future__ import annotations

import asyncio

import pytest
from app.api import routes
from app.main import app
from app.services import gpx_processing
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
    b'</trkseg></trk></gpx>'
)


@pytest.mark.parametrize(
    'path, data',
    [
        ('/v1/gpx/analyze', None),
        ('/v1/gpx/elevation', None),
        ('/v1/gpx/generate-waypoints', {'trail_prefix': 'ABC', 'step_size': '1'}),
    ],
)
def test_parsing_runs_off_the_event_loop(monkeypatch, path, data):
    calls = []

    def recording_analyze(*args, **kwargs):
        try:
            asyncio.get_running_loop()
            calls.append('event loop')
        except RuntimeError:
            calls.append('worker thread')
        return gpx_processing.analyze_gpx(*args, **kwargs)

    monkeypatch.setattr(routes, 'analyze_gpx', recording_analyze)
    response = TestClient(app).post(path, files={'file': ('t.gpx', GPX)}, data=data)
    assert response.status_code == 200, response.text
    assert calls == ['worker thread']
