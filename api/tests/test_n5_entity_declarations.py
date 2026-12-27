"""N5: a file that declares XML entities is refused before the full parse. A 20 MB file
could repeat one long entity up to 1.5 GB of text, past the size, point and element limits."""

from __future__ import annotations

import pytest
from app.main import app
from app.services import gpx_processing
from fastapi.testclient import TestClient

TRACK = '<trk><trkseg><trkpt lat="12" lon="-86"/><trkpt lat="12.01" lon="-86"/></trkseg></trk>'
ENDPOINTS = ['/v1/gpx/analyze', '/v1/gpx/elevation', '/v1/gpx/generate-waypoints']


def gpx(doctype: str = '', desc: str = '') -> bytes:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>{doctype}<gpx version="1.1" creator="t" '
        f'xmlns="http://www.topografix.com/GPX/1/1"><metadata><desc>{desc}</desc></metadata>{TRACK}</gpx>'
    ).encode()


def post(path: str, content: bytes):
    data = {'trail_prefix': 'ABC', 'step_size': '1'} if 'generate' in path else None
    return TestClient(app).post(path, files={'file': ('t.gpx', content)}, data=data)


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize(
    'declaration, reference',
    [
        ('<!ENTITY a "text">', '&a;'),
        ('<!ENTITY a "text">', ''),
        ('<!ENTITY a "x"><!ENTITY b "&a;&a;">', '&b;'),
        ('<!ENTITY a SYSTEM "file:///etc/hostname">', '&a;'),
        ('<!ENTITY % a "text">', ''),
    ],
    ids=['used', 'unused', 'nested', 'external', 'parameter'],
)
def test_entity_declarations_never_reach_the_full_parse(monkeypatch, path, declaration, reference):
    def full_parse_must_not_run(*args, **kwargs):
        raise AssertionError('full parse ran for a file that declares entities')

    monkeypatch.setattr(gpx_processing, 'parse_gpx_bytes', full_parse_must_not_run)
    response = post(path, gpx(f'<!DOCTYPE gpx [{declaration}]>', reference))
    assert response.status_code == 400
    assert response.json() == {
        'detail': 'GPX file declares XML entities (<!ENTITY>), which are not accepted.'
    }


@pytest.mark.parametrize('path', ENDPOINTS)
@pytest.mark.parametrize('doctype', ['', '<!DOCTYPE gpx>'])
def test_built_in_entities_and_character_references_are_accepted(path, doctype):
    response = post(path, gpx(doctype, '&lt;a&gt; &amp; &quot;caf&#233;&quot; &apos;'))
    assert response.status_code == 200, response.text
    if 'generate' in path:
        assert '&lt;a&gt; &amp; "café" \'</desc>' in response.text
