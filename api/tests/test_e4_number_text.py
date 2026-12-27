"""E4: exported numbers keep every digit without an exponent, and bounds stay in range."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

import battery
import pytest
from app.main import app
from fastapi.testclient import TestClient

NS = '{http://www.topografix.com/GPX/1/1}'
DECIMAL = re.compile(r'[+-]?(\d+(\.\d*)?|\.\d+)')  # xsd:decimal: no exponent


def generate(content: bytes) -> ET.Element:
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', content)},
        data={'trail_prefix': 'ABC', 'step_size': '0.05'},
    )
    assert response.status_code == 200, response.text
    return ET.fromstring(response.content)


def numbers(point: ET.Element) -> list[str]:
    return [point.get('lat'), point.get('lon'), *(point.findtext(f'{NS}{tag}') for tag in ('ele', 'hdop'))]


def test_small_values_come_back_exactly():
    source = ET.fromstring(battery.case_small_numbers())
    output = generate(battery.case_small_numbers())
    for path in (f'{NS}wpt', f'{NS}trk/{NS}trkseg/{NS}trkpt'):
        points = source.findall(path)
        assert points
        for before, after in zip(points, output.findall(path)):
            for expected, found in zip(numbers(before), numbers(after), strict=True):
                assert (expected is None) == (found is None)
                if expected is not None:
                    assert float(found) == float(expected)
                    assert DECIMAL.fullmatch(found), found


def test_large_values_have_no_exponent():
    waypoint = '<wpt lat="1" lon="1"><ele>1.5e17</ele></wpt>'
    output = generate(battery.gpx([[battery.meridian(3)]], waypoints=waypoint))
    assert output.findtext(f'{NS}wpt/{NS}ele') == '150000000000000000'


@pytest.mark.parametrize('longitudes', [('179.9999999999', '179.99'), ('179.9999999999', '179.9999999998')])
def test_bounds_never_round_up_to_180(longitudes):
    points = [battery.trkpt(10 + i / 100, lon) for i, lon in enumerate(longitudes)]
    bounds = generate(battery.gpx([[points]])).find(f'{NS}metadata/{NS}bounds')
    for name in ('minlon', 'maxlon'):
        assert -180 <= float(bounds.get(name)) < 180
    assert bounds.get('maxlon') == '179.99999999'
