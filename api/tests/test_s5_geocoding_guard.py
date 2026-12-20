"""S5: one client cannot monopolize reverse geocoding or the thread pool.

At most TRAILONE_REVERSE_GEOCODE_MAX_CONCURRENT geocoding requests run at once;
another is refused at once with 429 instead of queuing on the rate-limit lock.
nginx also rate-limits /v1/ per client address.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from app.api import routes
from app.core.config import get_settings
from app.main import app
from fastapi.testclient import TestClient

NGINX_CONF = Path(__file__).resolve().parents[2] / 'frontend' / 'nginx.conf'
GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
    b'</trkseg></trk></gpx>'
)


class BlockingGeocoder:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def reverse(self, latitude, longitude):
        self.entered.set()
        assert self.release.wait(10)
        return 'Somewhere'


def generate(client: TestClient, reverse_geocode: bool):
    return client.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', GPX)},
        data={'trail_prefix': 'ABC', 'step_size': '1', 'reverse_geocode': str(reverse_geocode).lower()},
    )


def test_default_concurrency():
    assert get_settings().reverse_geocode_max_concurrent == 1


def test_second_concurrent_geocoding_request_gets_429(monkeypatch):
    geocoder = BlockingGeocoder()
    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: geocoder)
    client = TestClient(app)
    first = {}
    worker = threading.Thread(target=lambda: first.setdefault('r', generate(client, True)))
    worker.start()
    try:
        assert geocoder.entered.wait(10)
        busy = generate(client, True)
        assert busy.status_code == 429
        assert busy.headers['Retry-After'] == '30'
        assert 'already running' in busy.json()['detail']
        # Requests without geocoding are not affected.
        assert generate(client, False).status_code == 200
        assert client.get('/v1/gpx/health/live').status_code == 200
    finally:
        geocoder.release.set()
        worker.join(10)
    assert first['r'].status_code == 200
    assert first['r'].headers['X-Geocoded-Resolved'] == '6'  # TH, KM01, HLF, TE, HGH, LWT
    # The slot is released afterwards.
    geocoder.release.set()
    assert generate(client, True).status_code == 200


def test_slot_released_when_processing_fails(monkeypatch):
    class FailingGeocoder:
        def reverse(self, latitude, longitude):
            raise RuntimeError('boom')

    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: FailingGeocoder())
    client = TestClient(app, raise_server_exceptions=False)
    assert generate(client, True).status_code == 500
    geocoder = BlockingGeocoder()
    geocoder.release.set()
    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: geocoder)
    assert generate(client, True).status_code == 200


def test_nginx_rate_limits_api_per_client():
    conf = NGINX_CONF.read_text()
    assert re.search(r'limit_req_zone\s+\$binary_remote_addr\s+zone=trailone_api:\d+m\s+rate=\d+r/m;', conf)
    location = conf[conf.index('location /v1/'):]
    assert re.search(r'limit_req\s+zone=trailone_api\s+burst=\d+\s+nodelay;', location)
    assert 'limit_req_status 429;' in location
