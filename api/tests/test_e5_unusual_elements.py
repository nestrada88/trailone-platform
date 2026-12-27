"""E5: empty, incomplete and unqualified details survive export, and none is invented."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import battery
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import gpx_processing as gp

CLIENT = TestClient(app)
G = '{http://www.topografix.com/GPX/1/1}'
X = '{urn:x}'
LEVELS = {
    'metadata': 'metadata', 'wpt': 'wpt', 'rte': 'rte', 'rtept': 'rte/rtept', 'trk': 'trk',
    'trkseg': 'trk/trkseg', 'trkpt': 'trk/trkseg/trkpt', 'gpx': '.',
}
NAMES = {'metadata': 'meta', 'wpt': 'w', 'rte': 'r', 'rtept': 'rp', 'trk': 't', 'trkseg': 's', 'trkpt': 'p', 'gpx': 'root'}


def post(source: bytes):
    return CLIENT.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', source, 'application/gpx+xml')},
        data={'trail_prefix': 'ODD', 'step_size': '0.1'},
    )


def generate(source: bytes) -> ET.Element:
    response = post(source)
    assert response.status_code == 200, response.text
    return ET.fromstring(response.content)


def at(root: ET.Element, level: str) -> ET.Element:
    path = LEVELS[level]
    return root if path == '.' else root.find('/'.join(G + part for part in path.split('/')))


def shape(element: ET.Element) -> tuple:
    """Everything a namespace-aware reader sees in an element."""
    return (element.tag, dict(element.attrib), (element.text or '').strip(), [shape(child) for child in element])


def document(metadata: str = '', point: str = '', root: str = f'xmlns="{battery.NS11}" xmlns:x="urn:x"') -> bytes:
    return (
        f'<gpx version="1.1" creator="t" {root}><metadata>{metadata}</metadata><trk><trkseg>'
        f'<trkpt lat="12" lon="-86">{point}</trkpt><trkpt lat="12.001" lon="-86"/></trkseg></trk></gpx>'
    ).encode()


@pytest.fixture(scope='module')
def out() -> ET.Element:
    return generate(battery.case_unusual_elements())


@pytest.mark.parametrize('level', [level for level in LEVELS if level not in ('trkseg', 'gpx')])
def test_a_link_without_address_and_text_is_kept(out, level):
    links = at(out, level).findall(f'{G}link')
    assert [link.get('href') for link in links][:1] == ['']
    assert len(links) == (2 if level == 'metadata' else 1)  # TrailOne adds its own to the metadata


def test_an_author_link_without_address_is_kept(out):
    assert [e.tag.removeprefix(G) for e in out.find(f'{G}metadata/{G}author')] == ['name', 'email', 'link']


def test_elements_without_a_link_get_none(out):
    assert out.findall(f'{G}trk/{G}trkseg/{G}trkpt')[2].find(f'{G}link') is None
    assert not [w for w in out.findall(f'{G}wpt')[1:] if w.find(f'{G}link') is not None]


@pytest.mark.parametrize('email, expected', [
    ('<email id="ana"/>', ('ana', '')),
    ('<email domain="example.com"/>', ('', 'example.com')),
    ('<email/>', ('', '')),
    ('<email id="" domain=""/>', ('', '')),
    ('<email id="a@b" domain="example.com"/>', ('a@b', 'example.com')),
    ('<email id="a&quot;&lt;b" domain="x&amp;y"/>', ('a"<b', 'x&y')),
    ('<email id="None" domain="example.com"/>', ('None', 'example.com')),  # the file's own text
])
def test_the_author_email_is_written_as_read(email, expected):
    author = generate(document(f'<author>{email}</author>')).find(f'{G}metadata/{G}author')
    assert [(e.get('id'), e.get('domain')) for e in author.findall(f'{G}email')] == [expected]


def test_no_email_is_added():
    assert generate(document('<author><name>A</name></author>')).find(f'{G}metadata/{G}author/{G}email') is None


@pytest.mark.parametrize('case, level', [
    *(('unusual_elements', level) for level in LEVELS),
    *(('gpx10_no_namespace', level) for level in LEVELS if level != 'metadata'),  # GPX 1.0 has none
])
def test_elements_without_a_namespace_stay_without_one(case, level):
    source, output = battery.CASES[case](), generate(battery.CASES[case]())
    name = NAMES[level]
    expected = next(ET.fromstring(source).iter(name))
    found = next(e for e in at(output, level).find(f'{G}extensions') if e.tag.endswith(name))
    assert shape(found) == shape(expected)
    assert found.find(f'{X}q/part').text == 'in x'


def test_gpx_and_unqualified_elements_are_told_apart(out):
    block = out.findall(f'{G}trk/{G}trkseg/{G}trkpt')[1].find(f'{G}extensions')
    assert [shape(e) for e in block] == [
        (f'{G}inherited', {}, 'GPX', []), ('none', {}, '', [(f'{G}back', {}, 'GPX', [])])]


def test_single_quotes_and_an_extension_with_its_own_default_namespace():
    inner = "<extensions><a xmlns=''>1</a><q xmlns=\"urn:q\"><r>2</r></q></extensions>"
    block = generate(document(point=inner)).find(f'{G}trk/{G}trkseg/{G}trkpt/{G}extensions')
    assert [e.tag for e in block.iter()][1:] == ['a', '{urn:q}q', '{urn:q}r']


def test_a_file_without_any_namespace_keeps_its_extensions():
    block = generate(document(point='<extensions><a>1</a><q xmlns="urn:q"/></extensions>', root='')).find(
        f'{G}trk/{G}trkseg/{G}trkpt/{G}extensions')
    assert [e.tag for e in block] == ['a', '{urn:q}q']


def test_the_words_alone_change_nothing():
    """xmlns="" in a text makes the file be read again; the result must be the same."""
    point = '<desc>{}</desc><extensions><x:a>1</x:a><b>2</b></extensions>'
    plain, mentioned = (
        generate(document(point=point.format(text))).find(f'{G}trk/{G}trkseg/{G}trkpt/{G}extensions')
        for text in ('text', '<![CDATA[<a xmlns="">]]>')
    )
    assert shape(plain) == shape(mentioned) and [e.tag for e in plain] == [f'{X}a', f'{G}b']


def test_gpx_names_inside_an_extension_are_not_counted_as_points():
    inner = '<extensions><a xmlns=""/><x:t><trk><trkseg><trkpt lat="1" lon="1"/></trkseg></trk></x:t></extensions>'
    block = generate(document(point=inner)).find(f'{G}trk/{G}trkseg/{G}trkpt/{G}extensions')
    assert block.find(f'{X}t/{G}trk/{G}trkseg/{G}trkpt') is not None and block[0].tag == 'a'


def test_accented_extension_text_is_kept_whatever_the_declared_encoding():
    source = '<?xml version="1.0" encoding="ISO-8859-1"?>'.encode() + document(
        point='<extensions><a xmlns="">Ca\u00f1\u00f3n</a></extensions>')
    assert generate(source).findtext(f'{G}trk/{G}trkseg/{G}trkpt/{G}extensions/a') == 'Ca\u00f1\u00f3n'


def test_a_gpx_name_without_a_namespace_is_refused_when_it_cannot_be_matched():
    """gpxpy takes <trkpt xmlns=""> for a track point; the browser does not."""
    source = document().replace(b'</trkseg>', b'<trkpt xmlns="" lat="12.002" lon="-86"/></trkseg>')
    response = post(source)
    assert response.status_code == 400 and 'could not be matched' in response.json()['detail']


def test_serializing_twice_gives_the_same_result():
    gpx = gp.parse_gpx_bytes(battery.case_unusual_elements())
    first, second = (ET.tostring(gp.serialize_source(gpx)) for _ in range(2))
    assert first == second
