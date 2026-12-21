"""B7: any upload filename yields a valid, ASCII-only Content-Disposition header.

The header carries an ASCII fallback (filename=) and the real name, UTF-8 and
percent-encoded (filename*=, RFC 6266 / RFC 5987).
"""

from __future__ import annotations

import re
from urllib.parse import unquote

import pytest
from app.main import app
from fastapi.testclient import TestClient

GPX = (
    b'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>'
    b'<trkpt lat="12" lon="-86"><ele>1</ele></trkpt><trkpt lat="12.01" lon="-86"><ele>2</ele></trkpt>'
    b'</trkseg></trk></gpx>'
)
HEADER = re.compile(r"""attachment; filename="([^"\\]*)"; filename\*=UTF-8''([A-Za-z0-9%._~-]+)""")


@pytest.mark.parametrize(
    'upload, real_name, fallback',
    [
        ('trail.gpx', 'trail_1.0_wpt.gpx', 'trail_1.0_wpt.gpx'),
        ('Volcán Mombacho.gpx', 'Volcán Mombacho_1.0_wpt.gpx', 'Volcan Mombacho_1.0_wpt.gpx'),
        ('ruta_火山.gpx', 'ruta_火山_1.0_wpt.gpx', 'ruta__1.0_wpt.gpx'),
        # the client percent-encodes '"' in multipart filenames (as browsers do)
        ('a"b;c=d.gpx', 'a%22b;c=d_1.0_wpt.gpx', 'a_22b_c_d_1.0_wpt.gpx'),
        ('C:\\Users\\x\\ruta.gpx', 'ruta_1.0_wpt.gpx', 'ruta_1.0_wpt.gpx'),
        ('../../etc/ruta.gpx', 'ruta_1.0_wpt.gpx', 'ruta_1.0_wpt.gpx'),
        ('火山.gpx', '火山_1.0_wpt.gpx', 'trail_1.0_wpt.gpx'),
    ],
)
def test_content_disposition(upload, real_name, fallback):
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': (upload, GPX)},
        data={'trail_prefix': 'ABC', 'step_size': '1'},
    )
    assert response.status_code == 200, response.text
    header = response.headers['content-disposition']
    header.encode('ascii')  # ASCII only
    match = HEADER.fullmatch(header)
    assert match, header
    assert match.group(1) == fallback
    assert unquote(match.group(2), encoding='utf-8', errors='strict') == real_name


@pytest.mark.parametrize(
    'raw, fallback',
    [
        ('a"b.gpx', 'a_b_1.0_wpt.gpx'),
        ('a\\"b.gpx', '_b_1.0_wpt.gpx'),
        ('line\r\nX-Evil: 1.gpx', 'line__X-Evil_ 1_1.0_wpt.gpx'),
        ('', 'trail_1.0_wpt.gpx'),
        (None, 'trail_1.0_wpt.gpx'),
    ],
)
def test_header_breaking_characters_never_reach_the_header(raw, fallback):
    from app.api.routes import _content_disposition

    header = _content_disposition(raw, 1.0)
    header.encode('ascii')
    assert '\r' not in header and '\n' not in header
    match = HEADER.fullmatch(header)
    assert match, header
    assert match.group(1) == fallback
