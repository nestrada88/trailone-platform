"""B20: no reply from the geocoder can make waypoint generation fail."""

from __future__ import annotations

import http.client
import json
import xml.etree.ElementTree as ET

import pytest
from app.api import routes
from app.main import app
from app.services.reverse_geocoding import NominatimReverseGeocoder
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"/><trkpt lat="12.01" lon="-86"/></trkseg></trk></gpx>'
)
REPLIES = {
    'bad-status-line': http.client.BadStatusLine('x'),
    'incomplete-read': http.client.IncompleteRead(b'x'),
    'deeply-nested': b'[' * 60_000,
    'huge-integer': b'{"x": ' + b'1' * 5000 + b'}',
    'not-utf8': b'\xff',
    'nul': json.dumps({'display_name': 'a\0b'}).encode(),
    'lone-surrogate': b'{"display_name": "a\\ud800b"}',
    'not-a-character': json.dumps({'display_name': 'a\uffffb'}).encode(),
}


def generate(monkeypatch, reply, headers=None):
    calls = []

    def transport(*args):
        calls.append(args)
        if isinstance(reply, Exception):
            raise reply
        return 200, reply

    geocoder = NominatimReverseGeocoder(
        'https://geo.example.test/reverse', 'Test/1.0', transport=transport,
        min_interval_s=0, sleep=lambda _: None,
    )
    monkeypatch.setattr(routes, '_geocoder', geocoder)
    response = TestClient(app, raise_server_exceptions=False).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', GPX)},
        data={'trail_prefix': 'ABC', 'step_size': '1', 'reverse_geocode': 'true'},
        headers=headers,
    )
    return response, calls


@pytest.mark.parametrize('reply', REPLIES.values(), ids=REPLIES)
def test_unusable_reply_leaves_the_descriptions(monkeypatch, reply):
    response, calls = generate(monkeypatch, reply)
    assert response.status_code == 200, response.text
    ET.fromstring(response.content)
    count = int(response.headers['X-Waypoints-Generated'])
    assert response.headers['X-Geocoded-Unresolved'] == str(count)
    assert '<desc>Trail Head</desc>' in response.text
    # A broken HTTP reply may be a passing fault and is retried; a complete one is not.
    assert len(calls) == count * (3 if isinstance(reply, Exception) else 1)


@pytest.mark.parametrize('reply', REPLIES.values(), ids=REPLIES)
def test_unusable_reply_still_streams_a_result(monkeypatch, reply):
    response, _ = generate(monkeypatch, reply, {'Accept': 'application/x-ndjson'})
    last = json.loads(response.text.splitlines()[-1])
    assert last['type'] == 'result' and last['geocoding']['resolved'] == 0


def test_ordinary_names_are_kept(monkeypatch):
    name = 'León \N{EN DASH} 富士山 \N{SNOW CAPPED MOUNTAIN}\ufe0f \N{HIKING BOOT} & <café>'
    response, _ = generate(monkeypatch, json.dumps({'display_name': name}).encode())
    wpt = ET.fromstring(response.content).find('{*}wpt/{*}desc')
    assert wpt.text == f'Trail Head — {name}'
