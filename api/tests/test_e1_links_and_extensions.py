"""E1: every source <link> and extension survives export, whatever characters it holds."""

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
TRAIL_ONE_LINK = 'https://es.wikiloc.com/wikiloc/user.do?id=18125352'
TRACK = '<trk><trkseg><trkpt lat="12" lon="-86">{}</trkpt><trkpt lat="12.001" lon="-86"/></trkseg></trk>'


def generate(content: bytes) -> ET.Element:
    response = CLIENT.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', content, 'application/gpx+xml')},
        data={'trail_prefix': 'LNK', 'step_size': '0.1'},
    )
    assert response.status_code == 200, response.text
    return ET.fromstring(response.content)


def with_point(inner: str, version: str = '1.1') -> bytes:
    ns = f'http://www.topografix.com/GPX/{version.replace(".", "/")}'
    return f'<gpx version="{version}" creator="t" xmlns="{ns}" xmlns:x="urn:x">{TRACK.format(inner)}</gpx>'.encode()


def links(element: ET.Element) -> list[tuple]:
    return [(e.get('href'), e.findtext(f'{G}text'), e.findtext(f'{G}type')) for e in element.findall(f'{G}link')]


def tags(element: ET.Element) -> list[str]:
    return [child.tag.removeprefix(G) for child in element]


@pytest.fixture(scope='module')
def out() -> ET.Element:
    return generate(battery.case_rich())


@pytest.mark.parametrize('path, expected', [
    ('wpt', [('https://example.com/w1?a=1&b=2', 'W & 1', 'text/html'), ('https://example.com/w2', None, None)]),
    ('rte', [('https://example.com/r1', None, None), ('https://example.com/r2', None, None)]),
    ('rte/rtept', [('https://example.com/rp1', None, None), ('https://example.com/rp2', None, None)]),
    ('trk', [('https://example.com/t1', None, None), ('https://example.com/t2', None, None)]),
    ('trk/trkseg/trkpt', [('https://example.com/p1', None, None), ('https://example.com/p2', 'P2', None)]),
])
def test_every_link_is_kept_in_order(out, path, expected):
    assert links(out.find('/'.join(G + part for part in path.split('/')))) == expected


def test_every_metadata_link_is_kept_before_trail_one(out):
    hrefs = [href for href, _, _ in links(out.find(f'{G}metadata'))]
    assert hrefs == ['https://example.com/m1', 'https://example.com/m2?x=1&y=2', TRAIL_ONE_LINK]
    assert links(out.find(f'{G}metadata/{G}author')) == [('https://example.com/a?x=1&y=2', None, None)]


def test_links_stay_in_schema_position(out):
    assert tags(out.find(f'{G}wpt')) == ['ele', 'time', 'name', 'desc', 'link', 'link', 'sym', 'type', 'extensions']
    assert tags(out.find(f'{G}trk')) == ['name', 'link', 'link', 'number', 'extensions', 'trkseg']
    assert tags(out.find(f'{G}metadata')) == [
        'name', 'desc', 'author', 'copyright', 'link', 'link', 'link', 'time', 'keywords', 'bounds', 'extensions']


def test_generated_waypoints_get_no_links(out):
    generated = [w for w in out.findall(f'{G}wpt') if (w.findtext(f'{G}name') or '').startswith('LNK_')]
    assert generated and all(not links(w) and w.find(f'{G}extensions') is None for w in generated)


def test_special_characters_in_extensions_are_kept():
    root = generate(with_point('<extensions><x:a k="a&lt;b&quot;&amp;">A &amp; B &lt; C</x:a></extensions>'))
    element = root.find(f'{G}trk/{G}trkseg/{G}trkpt/{G}extensions/{X}a')
    assert (element.text, element.get('k')) == ('A & B < C', 'a<b"&')


def test_extension_with_its_own_default_namespace_is_kept():
    root = generate(with_point('<extensions><q xmlns="urn:q"><r>1</r></q></extensions>'))
    assert root.findtext(f'{G}trk/{G}trkseg/{G}trkpt/{G}extensions/{{urn:q}}q/{{urn:q}}r') == '1'


def test_gpx10_url_and_private_element_with_ampersand():
    root = generate(with_point('<url>https://example.com/?a=1&amp;b=2</url><urlname>U &amp; V</urlname><x:p>P &amp; Q</x:p>', '1.0'))
    point = root.find(f'{G}trk/{G}trkseg/{G}trkpt')
    assert links(point) == [('https://example.com/?a=1&b=2', 'U & V', None)]
    assert point.findtext(f'{G}extensions/{X}p') == 'P & Q'


def test_special_characters_in_file_attributes_are_kept():
    src = ('<gpx version="1.1" creator="T &amp; &quot;C&quot;" xmlns="http://www.topografix.com/GPX/1/1"><metadata><author>'
           '<email id="a&amp;b" domain="example.com"/></author><copyright author="A &amp; &quot;B&quot;"/></metadata>'
           + TRACK.format('') + '</gpx>')
    metadata = generate(src.encode()).find(f'{G}metadata')
    assert metadata.find(f'{G}copyright').get('author') == 'A & "B"'
    assert metadata.find(f'{G}author/{G}email').get('id') == 'a&b'


def test_gpx11_file_without_a_version_attribute_keeps_links_and_extensions():
    src = with_point('<link href="https://example.com/1"/><extensions><x:a>1</x:a></extensions>').replace(b' version="1.1"', b'')
    point = generate(src).find(f'{G}trk/{G}trkseg/{G}trkpt')
    assert links(point) == [('https://example.com/1', None, None)]
    assert point.findtext(f'{G}extensions/{X}a') == '1'


def test_serializing_leaves_the_parsed_file_unchanged():
    gpx = gp.parse_gpx_bytes(battery.case_rich())
    first, second = (ET.tostring(gp.serialize_source(gpx)) for _ in range(2))
    assert first == second
    assert gpx.waypoints[0].link == 'https://example.com/w1?a=1&b=2' and gpx.waypoints[0].extensions


def test_a_link_inside_an_extension_is_not_a_point_link():
    root = generate(with_point('<link href="https://example.com/1"/><extensions><x:l><link href="https://example.com/no"/></x:l></extensions>'))
    assert links(root.find(f'{G}trk/{G}trkseg/{G}trkpt')) == [('https://example.com/1', None, None)]


def test_links_belong_to_the_right_point():
    pts = ''.join(
        f'<trkpt lat="{12 + i / 1000}" lon="-86">' + ''.join(f'<link href="https://example.com/{i}/{j}"/>' for j in range(i % 4)) + '</trkpt>'
        for i in range(12)
    )
    src = f'<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1"><trk><trkseg>{pts}</trkseg></trk></gpx>'
    found = [[href for href, _, _ in links(p)] for p in generate(src.encode()).iter(f'{G}trkpt')]
    assert found == [[f'https://example.com/{i}/{j}' for j in range(i % 4)] for i in range(12)]
