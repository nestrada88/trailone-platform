"""W2: GPX 1.0 <speed>, <course> and private elements survive the conversion to GPX 1.1."""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET

import battery
import pytest
from fastapi.testclient import TestClient

from app.main import app

CLIENT = TestClient(app)
G = '{http://www.topografix.com/GPX/1/1}'
G10 = '{http://www.topografix.com/GPX/1/0}'
TPX = '{http://www.garmin.com/xmlschemas/TrackPointExtension/v2}'
X = '{urn:x}'


def generate(content: bytes) -> ET.Element:
    response = CLIENT.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', content, 'application/gpx+xml')},
        data={'trail_prefix': 'GTN', 'step_size': '0.1'},
    )
    assert response.status_code == 200, response.text
    return ET.fromstring(response.content)


@pytest.fixture(scope='module')
def out() -> ET.Element:
    return generate(battery.case_gpx10_fields())


def tags(element: ET.Element) -> list[str]:
    return [child.tag for child in element]


def test_trackpoint_speed_and_course_become_trackpointextension_v2(out):
    pts = list(out.iter(f'{G}trkpt'))
    tpx = pts[0].find(f'{G}extensions/{TPX}TrackPointExtension')
    assert tags(tpx) == [f'{TPX}speed', f'{TPX}course']  # schema order
    assert [e.text for e in tpx] == ['1.250', '45.0']  # verbatim
    assert pts[0].find(f'{G}extensions/{X}q').text == 'R'


def test_existing_extension_is_merged_in_schema_order(out):
    tpx = list(out.iter(f'{G}trkpt'))[1].find(f'{G}extensions/{TPX}TrackPointExtension')
    assert tags(tpx) == [f'{TPX}hr', f'{TPX}speed', f'{TPX}bearing']
    assert [e.text for e in tpx] == ['120', '3', '7']
    assert len(list(out.iter(f'{G}trkpt'))[1].findall(f'{G}extensions/{TPX}TrackPointExtension')) == 1


def test_course_alone_and_no_fields():
    pts = list(generate(battery.case_gpx10_fields()).iter(f'{G}trkpt'))
    tpx = pts[2].find(f'{G}extensions/{TPX}TrackPointExtension')
    assert [(e.tag, e.text) for e in tpx] == [(f'{TPX}course', '0')]  # "0" is a value, kept
    assert pts[3].find(f'{G}extensions') is None  # nothing to carry: no empty <extensions>


def test_a_value_already_in_the_extension_is_not_overwritten(out):
    tpx = list(out.iter(f'{G}trkpt'))[4].find(f'{G}extensions/{TPX}TrackPointExtension')
    assert [(e.tag, e.text) for e in tpx] == [(f'{TPX}speed', '8.8')]


def test_waypoint_and_routepoint_keep_gpx10_elements(out):
    wpt = out.find(f'{G}wpt')
    assert wpt.findtext(f'{G}name') == 'Spring'
    ext = wpt.find(f'{G}extensions')
    assert [(e.tag, e.text) for e in ext] == [(f'{X}p', 'Q'), (f'{G10}course', '10.50'), (f'{G10}speed', '2.5')]
    assert ext.find(f'{X}p').get('a') == '1'
    rtept = out.find(f'{G}rte/{G}rtept')
    assert [(e.tag, e.text) for e in rtept.find(f'{G}extensions')] == [(f'{G10}course', '1'), (f'{G10}speed', '2')]


def test_private_elements_kept_at_every_level_in_schema_position(out):
    assert out.find(f'{G}extensions/{X}priv').get('kind') == 'root'
    assert tags(out)[-1] == f'{G}extensions'  # root extensions come last
    rte = out.find(f'{G}rte')
    assert tags(rte)[:2] == [f'{G}name', f'{G}extensions'] and rte.find(f'{G}extensions/{X}r').text == 'RR'
    trk = out.find(f'{G}trk')
    assert tags(trk) == [f'{G}name', f'{G}extensions', f'{G}trkseg']  # extensions before trkseg
    seg = trk.find(f'{G}trkseg')
    assert tags(seg)[-1] == f'{G}extensions' and seg.find(f'{G}extensions/{X}s').text == 'SS'
    for wpt in out.findall(f'{G}wpt'):
        if wpt.find(f'{G}extensions') is not None:
            assert tags(wpt)[-1] == f'{G}extensions'


def test_track_geometry_and_times_unchanged(out):
    pts = list(out.iter(f'{G}trkpt'))
    assert [(p.get('lat'), p.get('lon'), p.findtext(f'{G}ele')) for p in pts] == [
        ('12.0', '-86.0', '100.0'), ('12.001', '-86.0', '101.0'), ('12.002', '-86.0', '102.0'),
        ('12.003', '-86.0', '103.0'), ('12.004', '-86.0', '104.0'),
    ]
    assert pts[0].findtext(f'{G}time') == '2026-01-01T10:00:00Z'


def test_namespace_prefixes_are_readable():
    response = CLIENT.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', battery.case_gpx10_fields(), 'application/gpx+xml')},
        data={'trail_prefix': 'GTN', 'step_size': '0.1'},
    )
    head = response.text[: response.text.index('>', response.text.index('<gpx'))]
    assert 'xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v2"' in head
    assert 'xmlns:gpx10="http://www.topografix.com/GPX/1/0"' in head
    assert 'xmlns:x="urn:x"' in head


def test_gpx11_input_is_untouched():
    src = b'''<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1" xmlns:x="urn:x"><trk><trkseg>
<trkpt lat="12" lon="-86"><extensions><x:q>1</x:q></extensions></trkpt><trkpt lat="12.001" lon="-86"/></trkseg></trk></gpx>'''
    out = generate(src)
    pts = list(out.iter(f'{G}trkpt'))
    assert [(e.tag, e.text) for e in pts[0].find(f'{G}extensions')] == [(f'{X}q', '1')]
    assert pts[1].find(f'{G}extensions') is None
    assert out.find(f'{G}extensions') is None


def test_gpx10_without_extra_fields_gets_no_extensions():
    out = generate(battery.case_gpx10())
    assert not list(out.iter(f'{G}extensions'))


def test_analysis_of_gpx10_with_fields():
    response = CLIENT.post('/v1/gpx/analyze', files={'file': ('t.gpx', battery.case_gpx10_fields(), 'application/gpx+xml')})
    assert response.status_code == 200
    assert response.json()['total_points'] == 5


def test_large_gpx10_file_with_speed_on_every_point():
    n = 50_000
    body = ''.join(
        f'<trkpt lat="{12 + i * 1e-5:.6f}" lon="-86"><ele>{i % 300}</ele><course>{i % 360}</course><speed>{i % 7}.5</speed></trkpt>'
        for i in range(n)
    )
    src = f'<gpx version="1.0" creator="t" xmlns="http://www.topografix.com/GPX/1/0"><trk><trkseg>{body}</trkseg></trk></gpx>'.encode()
    started = time.monotonic()
    out = generate(src)
    elapsed = time.monotonic() - started
    speeds = [e.text for e in out.iter(f'{TPX}speed')]
    assert len(speeds) == n and speeds[:3] == ['0.5', '1.5', '2.5']
    assert elapsed < 60, elapsed
