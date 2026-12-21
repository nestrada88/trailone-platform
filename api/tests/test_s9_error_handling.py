"""S9: unexpected errors return a generic 500 without internal text; input errors stay 400."""

from __future__ import annotations

import pytest
from app.api import routes
from app.main import app
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
    b'</trkseg></trk></gpx>'
)


@pytest.mark.parametrize('error', [ValueError, UnicodeEncodeError, KeyError, RuntimeError])
def test_unexpected_error_is_a_generic_500(monkeypatch, error):
    def broken(*args, **kwargs):
        if error is UnicodeEncodeError:
            raise UnicodeEncodeError('latin-1', 'secret-internal-detail', 0, 1, 'boom')
        raise error('secret-internal-detail')

    monkeypatch.setattr(routes, 'analyze_gpx', broken)
    response = TestClient(app, raise_server_exceptions=False).post(
        '/v1/gpx/analyze', files={'file': ('t.gpx', GPX)}
    )
    assert response.status_code == 500
    assert response.json() == {'detail': 'Internal server error.'}
    assert 'secret' not in response.text


def test_unexpected_error_is_logged(monkeypatch, caplog):
    monkeypatch.setattr(routes, 'analyze_gpx', lambda *a, **k: (_ for _ in ()).throw(ValueError('logged-detail')))
    with caplog.at_level('ERROR'):
        TestClient(app, raise_server_exceptions=False).post('/v1/gpx/analyze', files={'file': ('t.gpx', GPX)})
    assert any('logged-detail' in (r.exc_text or '') or 'logged-detail' in str(r.exc_info) for r in caplog.records)


def test_input_errors_stay_400_with_their_message():
    response = TestClient(app).post('/v1/gpx/analyze', files={'file': ('t.gpx', b'<gpx><trk')})
    assert response.status_code == 400
    assert response.json()['detail'].startswith('Unable to parse GPX payload')
