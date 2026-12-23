"""Longitude +180 in exports.

GPX 1.1 (gpx.xsd, longitudeType) allows -180.0 <= value < 180.0: +180 is outside the
range, and a schema validator rejects the file. Input +180 is accepted (it is the same
meridian as -180), so every exported longitude of exactly +180 must be written as -180:
track points, route points, original waypoints, generated waypoints and the bounds.
No other coordinate may change.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import battery
import pytest
from fastapi.testclient import TestClient

from app.main import app

CLIENT = TestClient(app)
NS = battery.NS11
POINT_TAGS = ('wpt', 'rtept', 'trkpt')


def generate(content: bytes, prefix: str = 'BAT', step: str = '0.005', method: str = 'haversine') -> ET.Element:
    response = CLIENT.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', content, 'application/gpx+xml')},
        data={'trail_prefix': prefix, 'step_size': step, 'distance_method': method},
    )
    assert response.status_code == 200, response.text
    return ET.fromstring(response.content)


def points(root: ET.Element, tag: str) -> list[ET.Element]:
    return list(root.iter(f'{{{NS}}}{tag}'))


def lon_attributes(root: ET.Element) -> list[tuple[str, str]]:
    found = [(tag, p.get('lon')) for tag in POINT_TAGS for p in points(root, tag)]
    for b in root.iter(f'{{{NS}}}bounds'):
        found += [('bounds.minlon', b.get('minlon')), ('bounds.maxlon', b.get('maxlon'))]
    return found


def in_gpx11_range(text: str) -> bool:
    return -180.0 <= float(text) < 180.0


def canonical(lon: float) -> float:
    return -180.0 if lon == 180.0 else lon


# Every kind of exported point at +180, plus neighbours that must stay as they are.
MIXED = (
    f'<gpx version="1.1" creator="t" xmlns="{NS}">'
    '<wpt lat="10.0" lon="180"><name>east edge</name></wpt>'
    '<wpt lat="10.0" lon="-180.0"><name>west edge</name></wpt>'
    '<rte><rtept lat="10.0" lon="179.99999999"/><rtept lat="10.0" lon="+180.0"/></rte>'
    '<trk><trkseg>'
    '<trkpt lat="10.0" lon="179.9999"><ele>5</ele></trkpt>'
    '<trkpt lat="10.0" lon="180.000"><ele>5</ele></trkpt>'
    '<trkpt lat="10.0" lon="-179.9999"><ele>5</ele></trkpt>'
    '</trkseg></trk></gpx>'
).encode()

CASES = {
    'near_pole': battery.case_near_pole(),
    'mixed': MIXED,
}


@pytest.mark.parametrize('name', CASES)
def test_every_exported_longitude_is_in_the_gpx11_range(name):
    root = generate(CASES[name])
    outside = [(where, lon) for where, lon in lon_attributes(root) if not in_gpx11_range(lon)]
    assert outside == []


@pytest.mark.parametrize('name', CASES)
def test_positions_are_unchanged_apart_from_the_180_spelling(name):
    source, output = ET.fromstring(CASES[name]), generate(CASES[name])
    for tag in ('rtept', 'trkpt'):
        src, out = points(source, tag), points(output, tag)
        assert len(src) == len(out)
        for s, o in zip(src, out):
            assert float(o.get('lat')) == float(s.get('lat'))
            assert float(o.get('lon')) == canonical(float(s.get('lon')))
    src_wpts = points(source, 'wpt')
    for s, o in zip(src_wpts, points(output, 'wpt')[:len(src_wpts)]):
        assert float(o.get('lat')) == float(s.get('lat'))
        assert float(o.get('lon')) == canonical(float(s.get('lon')))


def test_values_below_180_keep_their_exact_text():
    output = generate(MIXED)
    texts = {p.get('lon') for tag in POINT_TAGS for p in points(output, tag)}
    assert {'179.99999999', '179.9999', '-179.9999', '-180.0'} <= texts


@pytest.mark.parametrize('name', CASES)
def test_bounds_contain_every_exported_point(name):
    output = generate(CASES[name])
    bounds = next(output.iter(f'{{{NS}}}bounds'))
    lo, hi = float(bounds.get('minlon')), float(bounds.get('maxlon'))
    lons = [float(p.get('lon')) for tag in POINT_TAGS for p in points(output, tag)]
    # The API writes bounds with 8 decimals.
    assert bounds.get('minlon') == f'{min(lons):.8f}' and bounds.get('maxlon') == f'{max(lons):.8f}'
    assert in_gpx11_range(bounds.get('minlon')) and in_gpx11_range(bounds.get('maxlon'))
    assert lo <= hi


def test_generated_trail_end_at_180_is_written_as_minus_180():
    output = generate(battery.case_near_pole())
    end = [w for w in points(output, 'wpt') if (w.findtext(f'{{{NS}}}name') or '') == 'BAT_TE']
    assert len(end) == 1 and float(end[0].get('lon')) == -180.0
