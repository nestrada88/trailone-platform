"""Streaming mode of /generate-waypoints (Accept: application/x-ndjson): progress
lines while place names are looked up, then the result; everything else unchanged."""

from __future__ import annotations

import asyncio
import json
import threading
import xml.etree.ElementTree as ET

import pytest
from app.api import routes
from app.main import app
from fastapi.testclient import TestClient

NS = '{http://www.topografix.com/GPX/1/1}'
NDJSON = {'Accept': 'application/x-ndjson'}


def gpx(points: int = 40) -> bytes:
    body = ''.join(f'<trkpt lat="{12 + i * 0.001:.6f}" lon="-86"><ele>{100 + i}</ele></trkpt>' for i in range(points))
    return f'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>{body}</trkseg></trk></gpx>'.encode()


class FakeGeocoder:
    def __init__(self, delay: float = 0.0, release: threading.Event | None = None):
        self.calls = 0
        self.delay = delay
        self.release = release

    def reverse(self, latitude, longitude):
        self.calls += 1
        if self.release is not None:
            assert self.release.wait(10)
        return None if self.calls == 2 else f'Place {self.calls}'


def post(client, *, geocode: bool, headers=None, prefix='ABC'):
    return client.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('Volcán.gpx', gpx())},
        data={'trail_prefix': prefix, 'step_size': '1', 'reverse_geocode': str(geocode).lower()},
        headers=headers or {},
    )


def lines(response):
    return [json.loads(line) for line in response.text.splitlines() if line]


def waypoint_view(gpx_text: str):
    root = ET.fromstring(gpx_text.encode())
    return [(w.findtext(f'{NS}name'), w.findtext(f'{NS}desc'), w.get('lat'), w.get('lon')) for w in root.findall(f'{NS}wpt')]


def test_progress_lines_then_result_matching_the_plain_response(monkeypatch):
    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: FakeGeocoder())
    client = TestClient(app)
    streamed = post(client, geocode=True, headers=NDJSON)
    assert streamed.status_code == 200
    assert streamed.headers['content-type'].startswith('application/x-ndjson')
    assert streamed.headers['x-accel-buffering'] == 'no'
    events = lines(streamed)
    start, *progress, result = events
    total = start['total']
    assert start == {'type': 'start', 'total': total} and total > 0
    assert [e['done'] for e in progress] == list(range(1, total + 1))
    assert all(e['type'] == 'progress' and e['total'] == total for e in progress)
    assert progress[-1]['resolved'] == total - 1 and progress[-1]['unresolved'] == 1
    assert result['type'] == 'result'
    assert result['filename'] == 'Volcán_1.0_wpt.gpx'
    assert result['reverse_geocoding'] == 'on'
    assert result['geocoding'] == {'resolved': total - 1, 'unresolved': 1, 'skipped': 0}

    plain = post(client, geocode=True)
    assert plain.headers['content-type'] == 'application/gpx+xml'
    assert result['waypoints_generated'] == int(plain.headers['x-waypoints-generated'])
    assert waypoint_view(result['gpx']) == waypoint_view(plain.text)


def test_stream_without_geocoding_has_only_start_and_result():
    events = lines(post(TestClient(app), geocode=False, headers=NDJSON))
    assert [e['type'] for e in events] == ['start', 'result']
    assert events[0]['total'] == 0
    assert events[1]['reverse_geocoding'] == 'off' and events[1]['geocoding'] is None


def test_plain_response_unchanged_without_ndjson_accept():
    response = post(TestClient(app), geocode=False, headers={'Accept': '*/*'})
    assert response.headers['content-type'] == 'application/gpx+xml'
    assert response.text.startswith('<?xml')


@pytest.mark.parametrize('case', ['bad prefix', 'geocoding busy'])
def test_errors_before_the_stream_stay_http_errors(monkeypatch, case):
    client = TestClient(app)
    if case == 'bad prefix':
        response = post(client, geocode=False, headers=NDJSON, prefix='abc')
        assert response.status_code == 400
    else:
        slots = threading.BoundedSemaphore(1)
        slots.acquire()  # another geocoding request is running
        monkeypatch.setattr(routes, '_geocode_slots', slots)
        monkeypatch.setattr(routes, 'get_geocoder', lambda settings: FakeGeocoder())
        response = post(client, geocode=True, headers=NDJSON)
        assert response.status_code == 429
    assert response.headers['content-type'] == 'application/json'


def test_failure_during_the_stream_is_an_error_line_and_releases_the_slot(monkeypatch):
    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: FakeGeocoder())
    monkeypatch.setattr(routes, '_geocode_slots', threading.BoundedSemaphore(1))

    def broken(*args, **kwargs):
        raise RuntimeError('secret-internal-detail')

    monkeypatch.setattr(routes, 'build_enriched_gpx_bytes', broken)
    response = post(TestClient(app), geocode=True, headers=NDJSON)
    events = lines(response)
    assert events[-1] == {'type': 'error', 'detail': 'Internal server error.'}
    assert 'secret' not in response.text
    assert routes._geocode_slots.acquire(blocking=False)  # released


def test_closing_the_stream_stops_lookups_and_releases_the_slot():
    """A client that disconnects cancels the generator: lookups stop, the slot is freed."""
    release = threading.Event()
    geocoder = FakeGeocoder(release=release)
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    analysis = routes.analyze_gpx(gpx(), 't.gpx', 200000)
    waypoints = routes.generate_waypoints(analysis['parsed']['points'], 'ABC', 1.0)

    async def scenario():
        stream = routes.progress_stream(
            analysis['gpx'], waypoints, geocoder, slots,
            max_waypoints=200, time_budget_s=60, filename='t_1.0_wpt.gpx',
        )
        first = json.loads(await stream.__anext__())
        assert first['type'] == 'start'
        await stream.aclose()  # what Starlette does when the client goes away
        release.set()  # let the lookup in flight finish

    asyncio.run(scenario())
    for _ in range(100):
        if slots.acquire(blocking=False):
            break
        threading.Event().wait(0.05)
    else:
        pytest.fail('slot not released after the stream was closed')
    assert geocoder.calls <= 1  # stopped after the lookup in flight


def test_slot_released_even_if_the_stream_is_never_read():
    geocoder = FakeGeocoder()
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    analysis = routes.analyze_gpx(gpx(), 't.gpx', 200000)
    waypoints = routes.generate_waypoints(analysis['parsed']['points'], 'ABC', 1.0)

    async def scenario():
        routes.progress_stream(
            analysis['gpx'], waypoints, geocoder, slots,
            max_waypoints=200, time_budget_s=60, filename='t_1.0_wpt.gpx',
        )  # response never sent: the iterator is not consumed
        await asyncio.sleep(0)

    asyncio.run(scenario())
    for _ in range(100):
        if slots.acquire(blocking=False):
            break
        threading.Event().wait(0.05)
    else:
        pytest.fail('slot leaked when the stream was never read')
