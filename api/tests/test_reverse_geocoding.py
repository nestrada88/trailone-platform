"""Tests for opt-in Nominatim reverse geocoding. No network access is used."""

from __future__ import annotations

import json
import socket
import time
import xml.etree.ElementTree as ET

import gpxpy.gpx
import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.main import app
from app.services import reverse_geocoding as rg
from app.services.reverse_geocoding import NominatimReverseGeocoder, apply_reverse_geocoding

ENDPOINT = 'https://geo.example.test/reverse'
GPX_NS = '{http://www.topografix.com/GPX/1/1}'


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeTransport:
    """Returns queued responses; a queued exception is raised instead."""

    def __init__(self, *responses) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers, timeout_s, max_bytes):
        self.calls.append((url, headers))
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def ok(name: str) -> tuple[int, bytes]:
    return 200, json.dumps({'display_name': f'  {name}  '}).encode()


def make(transport, clock=None, **kwargs) -> NominatimReverseGeocoder:
    clock = clock or FakeClock()
    return NominatimReverseGeocoder(
        kwargs.pop('endpoint', ENDPOINT),
        'TrailOne-Test/1.0',
        transport=transport,
        clock=clock,
        sleep=clock.sleep,
        **kwargs,
    )


# -- request shape -----------------------------------------------------------
def test_request_parameters_and_headers():
    transport = FakeTransport(ok('León, Nicaragua'))
    geocoder = make(transport, accept_language='es')
    assert geocoder.reverse(12.4379, -86.8780) == 'León, Nicaragua'
    url, headers = transport.calls[0]
    assert url == (
        f'{ENDPOINT}?format=jsonv2&addressdetails=0&lat=12.4379000&lon=-86.8780000'
    )
    assert headers['User-Agent'] == 'TrailOne-Test/1.0'
    assert headers['Accept'] == 'application/json'
    assert headers['Accept-Language'] == 'es'


def test_endpoint_with_existing_query_uses_ampersand():
    transport = FakeTransport(ok('X'))
    make(transport, endpoint=f'{ENDPOINT}?key=abc').reverse(1, 2)
    assert transport.calls[0][0].startswith(f'{ENDPOINT}?key=abc&format=jsonv2')


@pytest.mark.parametrize('endpoint', ['http://geo.example.test/reverse', 'ftp://x/y', 'https://', ''])
def test_endpoint_must_be_https(endpoint):
    with pytest.raises(ValueError, match='HTTPS'):
        make(FakeTransport(), endpoint=endpoint)


@pytest.mark.parametrize('lat,lon', [(91, 0), (0, 181), (float('nan'), 0), (0, float('inf'))])
def test_invalid_coordinates_raise(lat, lon):
    with pytest.raises(ValueError):
        make(FakeTransport()).reverse(lat, lon)


# -- rate limiting -----------------------------------------------------------
def test_minimum_interval_between_requests():
    clock = FakeClock()
    transport = FakeTransport(ok('A'), ok('B'))
    geocoder = make(transport, clock, min_interval_s=1.0)
    geocoder.reverse(1, 1)
    clock.now += 0.25
    geocoder.reverse(2, 2)
    assert clock.sleeps == [pytest.approx(0.75)]


def test_public_server_interval_is_never_below_one_second():
    geocoder = make(FakeTransport(), endpoint='https://nominatim.openstreetmap.org/reverse', min_interval_s=0.0)
    assert geocoder.min_interval_s == 1.0


def test_private_endpoint_may_use_shorter_interval():
    assert make(FakeTransport(), min_interval_s=0.2).min_interval_s == 0.2


# -- retries -----------------------------------------------------------------
def test_retries_network_errors_with_backoff_then_succeeds():
    clock = FakeClock()
    transport = FakeTransport(socket.timeout('timed out'), (503, b''), ok('Masaya'))
    geocoder = make(transport, clock, min_interval_s=0.0)
    assert geocoder.reverse(11.97, -86.09) == 'Masaya'
    assert clock.sleeps == [1.0, 2.0]
    assert len(transport.calls) == 3


def test_http_429_is_retried():
    transport = FakeTransport((429, b''), ok('Granada'))
    assert make(transport, min_interval_s=0.0).reverse(11.93, -85.95) == 'Granada'


@pytest.mark.parametrize('status', [301, 400, 403, 404])
def test_non_retryable_status_stops_immediately(status):
    transport = FakeTransport((status, b''))
    assert make(transport).reverse(1, 1) is None
    assert len(transport.calls) == 1


def test_gives_up_after_max_attempts():
    transport = FakeTransport(OSError('a'), OSError('b'), OSError('c'))
    assert make(transport, min_interval_s=0.0, max_attempts=3).reverse(1, 1) is None
    assert len(transport.calls) == 3


# -- responses ---------------------------------------------------------------
@pytest.mark.parametrize(
    'body',
    [b'not json', b'[1, 2]', b'\xff\xfe', b'x' * (rg.MAX_RESPONSE_BYTES + 1)],
)
def test_unusable_bodies_return_none_without_retry(body):
    transport = FakeTransport((200, body))
    assert make(transport).reverse(1, 1) is None
    assert len(transport.calls) == 1


@pytest.mark.parametrize('payload', [{}, {'display_name': ''}, {'display_name': 42}, {'error': 'Unable to geocode'}])
def test_no_place_returns_none(payload):
    assert make(FakeTransport((200, json.dumps(payload).encode()))).reverse(1, 1) is None


# -- cache -------------------------------------------------------------------
def test_success_is_cached():
    transport = FakeTransport(ok('Estelí'))
    geocoder = make(transport)
    assert geocoder.reverse(13.09, -86.35) == 'Estelí'
    assert geocoder.reverse(13.09, -86.35) == 'Estelí'
    assert len(transport.calls) == 1


def test_no_place_answer_is_cached():
    transport = FakeTransport((200, b'{}'))
    geocoder = make(transport)
    assert geocoder.reverse(0, 0) is None
    assert geocoder.reverse(0, 0) is None
    assert len(transport.calls) == 1


def test_failure_is_not_cached():
    # Reference defect: gpx-wpt-tag-revgeo caches "" after a failed lookup.
    transport = FakeTransport(OSError('down'), ok('Matagalpa'))
    geocoder = make(transport, min_interval_s=0.0, max_attempts=1)
    assert geocoder.reverse(12.92, -85.92) is None
    assert geocoder.reverse(12.92, -85.92) == 'Matagalpa'


def test_cache_is_bounded_lru():
    transport = FakeTransport(ok('A'), ok('B'), ok('C'), ok('A2'))
    geocoder = make(transport, min_interval_s=0.0, cache_size=2)
    geocoder.reverse(1, 1)
    geocoder.reverse(2, 2)
    geocoder.reverse(3, 3)  # evicts (1, 1)
    assert geocoder.reverse(1, 1) == 'A2'
    assert len(transport.calls) == 4


# -- applying to waypoints ---------------------------------------------------
def waypoints(*labels):
    return [
        gpxpy.gpx.GPXWaypoint(latitude=10 + i, longitude=-86 + i, name=f'TRK_{i}', description=label)
        for i, label in enumerate(labels)
    ]


def test_apply_appends_place_name_and_counts():
    items = waypoints('Trail Head', '1 km Marker', None)
    transport = FakeTransport(ok('El Crucero, Managua'), (200, b'{}'), ok('Nindirí'))
    summary = apply_reverse_geocoding(items, make(transport, min_interval_s=0.0), max_waypoints=10, time_budget_s=60)
    assert [w.description for w in items] == ['Trail Head \u2014 El Crucero, Managua', '1 km Marker', 'Nindirí']
    assert (summary.resolved, summary.unresolved, summary.skipped) == (2, 1, 0)
    assert [w.name for w in items] == ['TRK_0', 'TRK_1', 'TRK_2']


def test_apply_respects_waypoint_cap():
    items = waypoints('a', 'b', 'c')
    transport = FakeTransport(ok('P1'))
    summary = apply_reverse_geocoding(items, make(transport), max_waypoints=1, time_budget_s=60)
    assert (summary.resolved, summary.skipped) == (1, 2)
    assert [w.description for w in items] == ['a \u2014 P1', 'b', 'c']


def test_apply_respects_time_budget():
    clock = FakeClock()
    items = waypoints('a', 'b', 'c')
    transport = FakeTransport(ok('P1'), ok('P2'))
    geocoder = make(transport, clock, min_interval_s=5.0)
    summary = apply_reverse_geocoding(items, geocoder, max_waypoints=10, time_budget_s=4.0, clock=clock)
    # First request at t=0; the second waits 5 s, which exhausts the 4 s budget before the third.
    assert (summary.resolved, summary.skipped) == (2, 1)


# -- endpoint ----------------------------------------------------------------
TRACK = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><trkseg>
    <trkpt lat="12.000000" lon="-86.000000"><ele>100</ele></trkpt>
    <trkpt lat="12.005000" lon="-86.000000"><ele>150</ele></trkpt>
    <trkpt lat="12.010000" lon="-86.000000"><ele>120</ele></trkpt>
  </trkseg></trk>
</gpx>"""


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes, '_geocoder', None)
    return TestClient(app)


def post(client, **extra):
    data = {'trail_prefix': 'TRK', 'step_size': '0.5', 'distance_method': 'geodesic', **extra}
    return client.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('track.gpx', TRACK, 'application/gpx+xml')},
        data=data,
    )


def descriptions(body: bytes) -> dict[str, str]:
    root = ET.fromstring(body)
    return {
        w.findtext(f'{GPX_NS}name'): w.findtext(f'{GPX_NS}desc')
        for w in root.findall(f'{GPX_NS}wpt')
    }


def test_endpoint_default_is_off_and_makes_no_request(client, monkeypatch):
    def forbidden(*_a, **_k):
        raise AssertionError('geocoder must not be created when reverse_geocode is off')

    monkeypatch.setattr(routes, 'get_geocoder', forbidden)
    response = post(client)
    assert response.status_code == 200
    assert response.headers['X-Reverse-Geocoding'] == 'off'
    assert 'X-Geocoded-Resolved' not in response.headers
    assert descriptions(response.content)['TRK_TH'] == 'Trail Head'


def test_endpoint_on_appends_place_names(client, monkeypatch):
    transport = FakeTransport(*[ok(f'Place {i}') for i in range(20)])
    geocoder = make(transport, min_interval_s=0.0)
    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: geocoder)
    response = post(client, reverse_geocode='true')
    assert response.status_code == 200
    generated = int(response.headers['X-Waypoints-Generated'])
    assert response.headers['X-Reverse-Geocoding'] == 'on'
    assert int(response.headers['X-Geocoded-Resolved']) == generated
    # Waypoints sharing coordinates (here the lowest point is the trail head) hit the cache.
    root = ET.fromstring(response.content)
    distinct = {(w.get('lat'), w.get('lon')) for w in root.findall(f'{GPX_NS}wpt')}
    assert len(transport.calls) == len(distinct) < generated
    assert response.headers['X-Geocoded-Unresolved'] == '0'
    assert response.headers['X-Geocoded-Skipped'] == '0'
    descs = descriptions(response.content)
    assert descs['TRK_TH'] == 'Trail Head \u2014 Place 0'
    assert all(' \u2014 Place ' in d for d in descs.values())


def test_endpoint_geocoding_failure_still_returns_gpx(client, monkeypatch):
    transport = FakeTransport(*[(404, b'') for _ in range(20)])
    monkeypatch.setattr(routes, 'get_geocoder', lambda settings: make(transport))
    response = post(client, reverse_geocode='true')
    assert response.status_code == 200
    assert response.headers['X-Geocoded-Resolved'] == '0'
    assert int(response.headers['X-Geocoded-Unresolved']) == int(response.headers['X-Waypoints-Generated'])
    assert descriptions(response.content)['TRK_TE'] == 'Trail End'


@pytest.mark.parametrize('accept', ['*/*', 'application/x-ndjson'])
def test_misconfigured_endpoint_is_a_server_fault(client, monkeypatch, caplog, accept):
    """A bad server setting is a 500, not a 400; the reason goes to the log only."""
    settings = routes.get_settings().model_copy(update={'reverse_geocode_url': 'http://insecure.test/reverse'})
    monkeypatch.setattr(routes, '_geocoder', None)
    monkeypatch.setitem(app.dependency_overrides, routes.get_settings, lambda: settings)
    with caplog.at_level('ERROR'):
        client.headers['Accept'] = accept
        response = post(client, reverse_geocode='true')
    assert response.status_code == 500
    detail = response.json()['detail']
    assert 'server setting' in detail and 'without reverse geocoding' in detail
    assert 'HTTPS' not in detail and 'insecure.test' not in response.text
    assert any('must be a valid HTTPS URL' in record.getMessage() for record in caplog.records)
    assert post(client).status_code == 200  # generation without geocoding is not affected


# -- default transport against a local HTTP server ---------------------------
import http.server
import threading


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        routes_map = {
            '/ok': (200, {'Content-Type': 'application/json'}, b'{"display_name": "Local"}'),
            '/redirect': (302, {'Location': '/ok'}, b''),
            '/missing': (404, {}, b'nope'),
            '/big': (200, {}, b'x' * (rg.MAX_RESPONSE_BYTES + 100)),
        }
        status, headers, body = routes_map[self.path.split('?')[0]]
        # Record before responding, so the client never observes the response first.
        self.server.seen_agents.append(self.headers.get('User-Agent'))
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
    server.seen_agents = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


def test_transport_returns_body(local_server):
    base = f'http://127.0.0.1:{local_server.server_port}'
    status, body = rg.urllib_transport(f'{base}/ok', {'User-Agent': 'UA-1'}, 5, rg.MAX_RESPONSE_BYTES)
    assert (status, json.loads(body)) == (200, {'display_name': 'Local'})
    assert local_server.seen_agents == ['UA-1']


def test_transport_refuses_redirects(local_server):
    base = f'http://127.0.0.1:{local_server.server_port}'
    status, body = rg.urllib_transport(f'{base}/redirect', {}, 5, rg.MAX_RESPONSE_BYTES)
    assert (status, body) == (302, b'')
    assert len(local_server.seen_agents) == 1  # /ok was never requested


def test_transport_reports_http_errors(local_server):
    base = f'http://127.0.0.1:{local_server.server_port}'
    assert rg.urllib_transport(f'{base}/missing', {}, 5, rg.MAX_RESPONSE_BYTES) == (404, b'')


def test_transport_caps_body_read(local_server):
    base = f'http://127.0.0.1:{local_server.server_port}'
    status, body = rg.urllib_transport(f'{base}/big', {}, 5, rg.MAX_RESPONSE_BYTES)
    assert status == 200 and len(body) == rg.MAX_RESPONSE_BYTES + 1


def test_transport_connection_error_raises_oserror():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    with pytest.raises(OSError):
        rg.urllib_transport(f'http://127.0.0.1:{port}/ok', {}, 2, rg.MAX_RESPONSE_BYTES)


@pytest.mark.parametrize('slow_part', ['headers', 'body'])
def test_transport_limits_the_whole_reply(slow_part):
    """Each piece arrives well within the timeout, but the reply as a whole does not."""
    with socket.create_server(('127.0.0.1', 0)) as server:
        def trickle():
            connection, _ = server.accept()
            with connection:
                connection.recv(4096)
                connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n')
                connection.sendall(b'X-Slow: ' if slow_part == 'headers' else b'\r\n')
                try:
                    for _ in range(100):
                        connection.sendall(b'x')
                        time.sleep(0.05)
                except OSError:
                    pass  # the client gave up, as it should

        threading.Thread(target=trickle, daemon=True).start()
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            rg.urllib_transport(f'http://127.0.0.1:{server.getsockname()[1]}/', {}, 0.4, rg.MAX_RESPONSE_BYTES)
        assert 0.3 < time.monotonic() - started < 2


def test_slow_reply_is_retried_then_unresolved():
    transport = FakeTransport(*[TimeoutError('The reply took too long.')] * 3)
    assert make(transport).reverse(1.0, 1.0) is None
    assert len(transport.calls) == 3
