"""E2: a failed place-name lookup never writes the waypoint's coordinates to the log."""

from __future__ import annotations

import logging
import urllib.error

import pytest

from app.services.reverse_geocoding import NominatimReverseGeocoder

ENDPOINT = 'https://geo.example.test/reverse'


@pytest.mark.parametrize('response', [
    (404, b''), (200, b'not json'), (200, b'[]'), (200, b'x' * 70_000), (503, b''), (429, b''),
    urllib.error.URLError('no route'), TimeoutError('timed out'),
])
def test_failed_lookup_logs_the_reason_without_coordinates(caplog, response):
    def transport(url, headers, timeout_s, max_bytes):
        if isinstance(response, BaseException):
            raise response
        return response

    geocoder = NominatimReverseGeocoder(ENDPOINT, 'Test/1.0', transport=transport, sleep=lambda s: None)
    with caplog.at_level(logging.DEBUG):
        assert geocoder.reverse(12.3456789, -86.7654321) is None
    assert caplog.records, 'the failure must still be logged'
    for text in ('12.34', '86.76'):
        assert text not in caplog.text
