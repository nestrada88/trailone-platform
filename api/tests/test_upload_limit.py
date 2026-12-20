"""Upload ceiling: a GPX file of exactly 20.0 MiB is accepted; one byte more is rejected."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app

CEILING_BYTES = 20 * 1024 * 1024  # 20.0 MiB
# frontend/nginx.conf client_max_body_size, in bytes (21m).
NGINX_CONF = Path(__file__).resolve().parents[2] / 'frontend' / 'nginx.conf'

HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1">\n'
    '<trk><trkseg>\n'
)
TAIL = '</trkseg></trk>\n</gpx>\n'


def gpx_of_size(size: int) -> bytes:
    """Valid GPX of exactly ``size`` bytes: a short track padded with an XML comment."""
    points = ''.join(
        f'<trkpt lat="{12 + i * 0.001:.6f}" lon="-86.000000"><ele>{100 + i}</ele></trkpt>\n'
        for i in range(50)
    )
    fixed = len((HEAD + points + TAIL).encode()) + len('<!--  -->\n')
    padding = size - fixed
    assert padding > 0
    body = HEAD + points + '<!-- ' + 'x' * padding + ' -->\n' + TAIL
    data = body.encode()
    assert len(data) == size
    return data


def nginx_limit_bytes() -> int:
    match = re.search(r'client_max_body_size\s+(\d+)([km]?);', NGINX_CONF.read_text())
    assert match, 'client_max_body_size must be set in frontend/nginx.conf'
    number, unit = int(match.group(1)), match.group(2)
    return number * {'': 1, 'k': 1024, 'm': 1024 * 1024}[unit]


def post_analyze(client: TestClient, content: bytes):
    return client.post('/v1/gpx/analyze', files={'file': ('track.gpx', content, 'application/gpx+xml')})


def test_configured_ceiling_is_20_mib():
    assert get_settings().max_upload_size_bytes == CEILING_BYTES


def test_file_of_exactly_20_mib_is_accepted():
    response = post_analyze(TestClient(app), gpx_of_size(CEILING_BYTES))
    assert response.status_code == 200, response.text
    assert response.json()['total_points'] == 50


def test_one_byte_over_20_mib_is_rejected_with_400():
    response = post_analyze(TestClient(app), gpx_of_size(CEILING_BYTES + 1))
    assert response.status_code == 400
    assert response.json() == {
        'detail': f'Uploaded GPX file exceeds the configured limit of {CEILING_BYTES} bytes.'
    }


@pytest.mark.parametrize(
    'extra_fields',
    [
        {},
        {'trail_prefix': 'ABCDEF', 'step_size': '100', 'distance_method': 'haversine'},
    ],
)
def test_nginx_limit_admits_largest_allowed_request(extra_fields):
    """The full multipart body for a 20.0 MiB file must fit under nginx's limit."""
    import httpx

    request = httpx.Request(
        'POST',
        'http://localhost/v1/gpx/generate-waypoints',
        files={'file': ('a' * 200 + '.gpx', gpx_of_size(CEILING_BYTES), 'application/gpx+xml')},
        data=extra_fields,
    )
    body = request.read()
    limit = nginx_limit_bytes()
    assert CEILING_BYTES < len(body) <= limit, (len(body), limit)
