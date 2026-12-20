"""S1/S6: oversized request bodies are refused before they are read into memory,
and the API port is published on the loopback interface only."""

from __future__ import annotations

import re
from pathlib import Path

from app.core.config import get_settings
from app.main import app
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
MiB = 1024 * 1024


def test_request_body_limit_matches_nginx():
    settings = get_settings()
    match = re.search(r'client_max_body_size\s+(\d+)m;', (ROOT / 'frontend' / 'nginx.conf').read_text())
    assert match
    assert settings.max_request_body_bytes == int(match.group(1)) * MiB
    assert settings.max_request_body_bytes > settings.max_upload_size_bytes


def test_declared_oversize_body_is_refused_with_413():
    limit = get_settings().max_request_body_bytes
    body = b'x' * (limit + 1)
    response = TestClient(app).post(
        '/v1/gpx/analyze',
        content=body,
        headers={'Content-Type': 'multipart/form-data; boundary=B'},
    )
    assert response.status_code == 413
    assert response.json() == {'detail': f'Request body exceeds the limit of {limit} bytes.'}


def test_streamed_oversize_body_without_length_is_refused_with_413():
    limit = get_settings().max_request_body_bytes

    def chunks():
        # A well-formed multipart body whose file part is larger than the limit.
        yield (b'--B\r\nContent-Disposition: form-data; name="file"; filename="big.gpx"\r\n'
               b'Content-Type: application/gpx+xml\r\n\r\n')
        chunk = b' ' * MiB
        for _ in range(limit // MiB + 2):
            yield chunk
        yield b'\r\n--B--\r\n'

    response = TestClient(app).post(
        '/v1/gpx/analyze',
        content=chunks(),
        headers={'Content-Type': 'multipart/form-data; boundary=B'},
    )
    assert response.status_code == 413


def test_small_requests_unaffected():
    client = TestClient(app)
    assert client.get('/v1/gpx/health/live').status_code == 200
    gpx = (
        b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
        b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
        b'</trkseg></trk></gpx>'
    )
    assert client.post('/v1/gpx/analyze', files={'file': ('t.gpx', gpx)}).status_code == 200


def test_api_port_published_on_loopback_only():
    compose = (ROOT / 'docker-compose.yml').read_text()
    assert '"127.0.0.1:8000:8000"' in compose
    assert '"8000:8000"' not in compose
