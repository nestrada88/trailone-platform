"""B1: a GPX 1.0 upload must keep every generated waypoint and produce valid GPX 1.1."""

from __future__ import annotations

import xml.etree.ElementTree as ET

from app.main import app
from fastapi.testclient import TestClient

GPX11 = '{http://www.topografix.com/GPX/1/1}'


def gpx(version: str, namespace: str) -> bytes:
    points = ''.join(
        f'<trkpt lat="{12 + i * 0.001:.6f}" lon="-86.000000"><ele>{100 + i}</ele></trkpt>'
        for i in range(30)
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><gpx version="{version}" creator="t" '
        f'xmlns="{namespace}"><wpt lat="12" lon="-86"><name>OLD</name></wpt>'
        f'<trk><trkseg>{points}</trkseg></trk></gpx>'
    ).encode()


def generate(content: bytes):
    return TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', content, 'application/gpx+xml')},
        data={'trail_prefix': 'ABC', 'step_size': '1'},
    )


def check_output(content: bytes) -> None:
    response = generate(content)
    assert response.status_code == 200, response.text
    root = ET.fromstring(response.content)
    assert root.tag == f'{GPX11}gpx'
    assert root.get('version') == '1.1'
    names = [w.findtext(f'{GPX11}name') for w in root.findall(f'{GPX11}wpt')]
    generated = int(response.headers['X-Waypoints-Generated'])
    assert names[0] == 'OLD'  # existing waypoint preserved
    assert len(names) - 1 == generated
    assert 'ABC_TH' in names and 'ABC_TE' in names
    assert len(root.findall(f'{GPX11}trk/{GPX11}trkseg/{GPX11}trkpt')) == 30


def test_gpx_10_input_keeps_generated_waypoints():
    check_output(gpx('1.0', 'http://www.topografix.com/GPX/1/0'))


def test_gpx_11_input_unchanged():
    check_output(gpx('1.1', 'http://www.topografix.com/GPX/1/1'))
