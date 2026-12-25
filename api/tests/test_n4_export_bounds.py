"""N4: the limit on GPX files processed at once covers marker generation and export, not
only parsing; a request with reverse geocoding does not hold a place during its lookups."""

from __future__ import annotations

import threading

import pytest
from app.api import routes
from app.main import app
from app.services import gpx_processing
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"/><trkpt lat="12.01" lon="-86"/></trkseg></trk></gpx>'
)
MODES = {'plain': {}, 'stream': {'Accept': 'application/x-ndjson'}}


def generate(headers, prefix='ABC', geocode='false'):
    client = TestClient(app, raise_server_exceptions=False)
    data = {'trail_prefix': prefix, 'step_size': '1', 'reverse_geocode': geocode}
    return client.post('/v1/gpx/generate-waypoints', files={'file': ('t.gpx', GPX)}, data=data, headers=headers)


@pytest.fixture
def slots(monkeypatch):
    semaphore = threading.BoundedSemaphore(2)
    monkeypatch.setattr(routes, '_parse_slots', semaphore)
    return semaphore


def free(slots) -> int:
    """How many places are free; a stream gives its place back just after its last line."""
    taken = 0
    while slots.acquire(timeout=0.5):
        taken += 1
    for _ in range(taken):
        slots.release()
    return taken


@pytest.mark.parametrize('headers', MODES.values(), ids=MODES)
def test_exports_never_exceed_the_limit(monkeypatch, slots, headers):
    lock = threading.Lock()
    running = peak = 0

    def slow_export(*args):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        threading.Event().wait(0.1)
        try:
            return gpx_processing.build_enriched_gpx_bytes(*args)
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(routes, 'build_enriched_gpx_bytes', slow_export)
    statuses = []
    workers = [threading.Thread(target=lambda: statuses.append(generate(headers).status_code)) for _ in range(6)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(20)
    assert statuses == [200] * 6
    assert peak == 2
    assert free(slots) == 2


@pytest.mark.parametrize('headers', MODES.values(), ids=MODES)
def test_place_is_given_back_after_an_error(monkeypatch, slots, headers):
    assert generate(headers, prefix='abc').status_code == 400
    assert free(slots) == 2

    def broken(*args):
        raise RuntimeError

    monkeypatch.setattr(routes, 'build_enriched_gpx_bytes', broken)
    generate(headers)
    assert free(slots) == 2


@pytest.mark.parametrize('headers', MODES.values(), ids=MODES)
def test_busy_server_answers_503(monkeypatch, slots, headers):
    monkeypatch.setattr(routes.get_settings(), 'parse_wait_timeout_s', 0.1)
    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: object())
    monkeypatch.setattr(routes, '_geocode_slots', threading.BoundedSemaphore(1))
    slots.acquire()
    slots.acquire()
    for geocode in ('false', 'true'):
        response = generate(headers, geocode=geocode)
        assert response.status_code == 503
        assert response.headers['Retry-After'] == '10'
    assert routes._geocode_slots.acquire(blocking=False)  # given back too


@pytest.mark.parametrize('headers', MODES.values(), ids=MODES)
def test_lookups_do_not_hold_a_place(monkeypatch, slots, headers):
    free_during_lookup = []

    class Geocoder:
        def reverse(self, latitude, longitude):
            if not free_during_lookup:
                free_during_lookup.append(free(slots))

    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: Geocoder())
    monkeypatch.setattr(routes, '_geocode_slots', threading.BoundedSemaphore(1))
    assert generate(headers, geocode='true').status_code == 200
    assert free_during_lookup == [2]
    assert free(slots) == 2
