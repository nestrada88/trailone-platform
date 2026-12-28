"""GPX fixtures for the step-verification battery, including outlier cases.

Each builder returns GPX bytes. Coordinates are written as given (``repr`` of the
float unless a literal string is passed), so a test controls the exact text.
Used by test_v1_analysis_report.py and scripts/gen_verify_fixtures.py.
"""

from __future__ import annotations

import math
import random

NS11 = 'http://www.topografix.com/GPX/1/1'
NS10 = 'http://www.topografix.com/GPX/1/0'
EARTH_RADIUS_M = 6_371_000


def _fmt(value) -> str:
    return value if isinstance(value, str) else repr(value)


def trkpt(lat, lon, ele=None, time: str | None = None) -> str:
    inner = ''
    if ele is not None:
        inner += f'<ele>{_fmt(ele)}</ele>'
    if time is not None:
        inner += f'<time>{time}</time>'
    return f'<trkpt lat="{_fmt(lat)}" lon="{_fmt(lon)}">{inner}</trkpt>'


def gpx(tracks: list[list[list[str]]], *, waypoints: str = '', version: str = '1.1') -> bytes:
    """tracks -> segments -> pre-rendered <trkpt> strings."""
    ns = NS11 if version == '1.1' else NS10
    body = ''.join(
        '<trk>' + ''.join('<trkseg>' + ''.join(seg) + '</trkseg>' for seg in track) + '</trk>'
        for track in tracks
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><gpx version="{version}" creator="battery" '
        f'xmlns="{ns}">{waypoints}{body}</gpx>'
    ).encode()


def meridian(n: int, lat0: float = 12.0, step_deg: float = 0.001, lon: float = -86.0,
             ele0: float | None = 100.0) -> list[str]:
    return [
        trkpt(round(lat0 + i * step_deg, 9), lon, None if ele0 is None else ele0 + i)
        for i in range(n)
    ]


# --- independent reference distances (not geopy, not the app) -------------------------

def haversine_3d(a: tuple, b: tuple) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    horizontal = EARTH_RADIUS_M * 2 * math.atan2(math.sqrt(h), math.sqrt(1 - h))
    dz = (b[2] - a[2]) if a[2] is not None and b[2] is not None else 0.0
    return math.hypot(horizontal, dz)


def geodesic_3d(a: tuple, b: tuple) -> float:
    from geographiclib.geodesic import Geodesic  # the library geopy builds on, called directly

    horizontal = Geodesic.WGS84.Inverse(a[0], a[1], b[0], b[1])['s12']
    dz = (b[2] - a[2]) if a[2] is not None and b[2] is not None else 0.0
    return math.hypot(horizontal, dz)


# --- named outlier cases -----------------------------------------------------------

def case_two_points() -> bytes:
    return gpx([[[trkpt(12.0, -86.0, 100.0), trkpt(12.01, -86.0, 110.0)]]])


def case_exact_multiple() -> bytes:
    """101 points 0.001 deg apart along a meridian: a marker can fall on the last point."""
    return gpx([[meridian(101)]])


def case_gaps() -> bytes:
    """Two tracks, three segments; the gaps are about 105 km and 55 km."""
    return gpx([
        [meridian(20, 12.0), meridian(20, 13.0, ele0=500.0)],
        [meridian(20, 13.5, ele0=50.0)],
    ])


def case_partial_elevation() -> bytes:
    pts = [trkpt(12.0 + i * 0.001, -86.0, None if i % 3 == 0 else 200.0 + i) for i in range(30)]
    return gpx([[pts]])


def case_no_elevation() -> bytes:
    return gpx([[meridian(30, ele0=None)]])


def case_duplicates() -> bytes:
    pts = []
    for i in range(20):
        p = trkpt(12.0 + i * 0.001, -86.0, 100.0 + i)
        pts += [p, p] if i % 4 == 0 else [p]
    return gpx([[pts]])


def case_high_precision() -> bytes:
    pts = [
        trkpt('12.123456789012345', '-86.000000100', '123.456789123'),
        trkpt('+12.1244567890123456789', '-8.60000002e1', ' 124.5 '),
        trkpt('1.21254567890123e1', '-86.0000001', '-0.0'),
    ]
    return gpx([[pts]])


def case_antimeridian() -> bytes:
    """Crosses 180 deg: about 22 m of real distance between two points."""
    return gpx([[[trkpt(10.0, 179.9999, 5.0), trkpt(10.0, -179.9999, 5.0), trkpt(10.0, -179.9997, 5.0)]]])


def case_near_pole() -> bytes:
    return gpx([[[trkpt(89.9999, 0.0, 1.0), trkpt(89.9999, 90.0, 1.0), trkpt(89.9998, 180.0, 1.0)]]])


def case_times() -> bytes:
    pts = [
        trkpt(12.0, -86.0, 1.0, '2026-01-01T10:00:00.250Z'),
        trkpt(12.001, -86.0, 1.0, '2026-01-01T12:00:05+02:00'),  # 10:00:05Z
        trkpt(12.002, -86.0, 1.0),
        trkpt(12.003, -86.0, 1.0, '2026-01-01T10:00:03'),  # no offset: UTC; goes backwards
        trkpt(12.004, -86.0, 1.0, '2026-01-01T10:00:10Z'),
    ]
    return gpx([[pts]])


def case_microsecond_times() -> bytes:
    """Times that differ, and go backwards, by less than a millisecond."""
    times = [
        '2026-01-01T10:00:00.0005Z',
        '2026-01-01T10:00:00.0002Z',  # 0.3 ms backwards
        '2026-01-01T12:00:00.000199+02:00',  # 10:00:00.000199Z: 1 microsecond backwards
        '2026-01-01T10:00:00.0001999Z',  # the same microsecond: further digits are cut
        '2026-01-01T10:00:00.0001991',  # still the same: not a step backwards
        '2026-01-01T10:00:00.9999999Z',  # cut to .999999, not rounded up to 10:00:01
        '2026-01-01T10:00:01.000001Z',
    ]
    wpt = '<wpt lat="12.0005" lon="-86.0"><time>2026-01-01T09:00:00.000123Z</time><name>Spring</name></wpt>'
    return gpx([[[trkpt(round(12.0 + i * 0.001, 9), -86.0, 1.0, t) for i, t in enumerate(times)]]], waypoints=wpt)


def case_gpx10() -> bytes:
    return gpx([[meridian(15)]], version='1.0')


def case_source_waypoints() -> bytes:
    wpts = (
        '<wpt lat="12.0005" lon="-86.0"><ele>10</ele><name> Spring  café </name><desc>water</desc></wpt>'
        '<wpt lat="12.0105" lon="-86.0001"><name><![CDATA[Camp <A&B>]]></name></wpt>'
    )
    return gpx([[meridian(25)]], waypoints=wpts)


def case_shorter_than_step() -> bytes:
    return gpx([[meridian(3)]])


def case_zero_length() -> bytes:
    return gpx([[[trkpt(12.0, -86.0, 50.0)] * 5]])


def case_tied_extremes() -> bytes:
    eles = [100.0, 300.0, 200.0, 300.0, 100.0, 50.0, 50.0]
    return gpx([[[trkpt(12.0 + i * 0.001, -86.0, e) for i, e in enumerate(eles)]]])


def case_points(n: int) -> bytes:
    """n points on a slow spiral (no two pairs alike)."""
    pts = [
        trkpt(round(12.0 + i * 1e-5, 9), round(-86.0 + 1e-5 * math.sin(i / 7), 9), round(100 + 5 * math.sin(i / 50), 3))
        for i in range(n)
    ]
    return gpx([[pts]])


def random_track(seed: int) -> bytes:
    rnd = random.Random(seed)
    tracks = []
    lat, lon = rnd.uniform(-60, 60), rnd.uniform(-170, 170)
    for _ in range(rnd.randint(1, 2)):
        segments = []
        for _ in range(rnd.randint(1, 3)):
            seg = []
            for _ in range(rnd.randint(2, 120)):
                lat += rnd.uniform(-0.002, 0.002)
                lon += rnd.uniform(-0.002, 0.002)
                ele = None if rnd.random() < 0.1 else round(rnd.uniform(0, 3000), 2)
                seg.append(trkpt(round(lat, 7), round(lon, 7), ele))
            segments.append(seg)
            lat += rnd.uniform(-0.05, 0.05)  # gap before the next segment
        tracks.append(segments)
    return gpx(tracks)


CASES = {
    'two_points': case_two_points,
    'exact_multiple': case_exact_multiple,
    'gaps': case_gaps,
    'partial_elevation': case_partial_elevation,
    'no_elevation': case_no_elevation,
    'duplicates': case_duplicates,
    'high_precision': case_high_precision,
    'antimeridian': case_antimeridian,
    'near_pole': case_near_pole,
    'times': case_times,
    'microsecond_times': case_microsecond_times,
    'gpx10': case_gpx10,
    'source_waypoints': case_source_waypoints,
    'shorter_than_step': case_shorter_than_step,
    'zero_length': case_zero_length,
    'tied_extremes': case_tied_extremes,
}


def case_gpx10_fields() -> bytes:
    """GPX 1.0 with speed, course and private elements at every level (W2)."""
    return b'''<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.0" creator="battery" xmlns="http://www.topografix.com/GPX/1/0" xmlns:x="urn:x" xmlns:ns3="http://www.garmin.com/xmlschemas/TrackPointExtension/v2">
<name>G10</name><x:priv kind="root">P</x:priv>
<wpt lat="12.0005" lon="-86.0"><ele>5</ele><course>10.50</course><speed>2.5</speed><name>Spring</name><x:p a="1">Q</x:p></wpt>
<rte><name>R</name><x:r>RR</x:r><rtept lat="12.0" lon="-86.0"><course>1</course><speed>2</speed></rtept><rtept lat="12.01" lon="-86.0"/></rte>
<trk><name>TN</name><x:t>TT</x:t><trkseg><x:s>SS</x:s>
<trkpt lat="12.0" lon="-86.0"><ele>100</ele><time>2026-01-01T10:00:00Z</time><course>45.0</course><speed>1.250</speed><x:q>R</x:q></trkpt>
<trkpt lat="12.001" lon="-86.0"><ele>101</ele><time>2026-01-01T10:01:00Z</time><speed>3</speed><ns3:TrackPointExtension><ns3:hr>120</ns3:hr><ns3:bearing>7</ns3:bearing></ns3:TrackPointExtension></trkpt>
<trkpt lat="12.002" lon="-86.0"><ele>102</ele><time>2026-01-01T10:02:00Z</time><course>0</course></trkpt>
<trkpt lat="12.003" lon="-86.0"><ele>103</ele><time>2026-01-01T10:03:00Z</time></trkpt>
<trkpt lat="12.004" lon="-86.0"><ele>104</ele><speed>9.9</speed><ns3:TrackPointExtension><ns3:speed>8.8</ns3:speed></ns3:TrackPointExtension></trkpt>
</trkseg></trk></gpx>'''


CASES['gpx10_fields'] = case_gpx10_fields


def case_rich() -> bytes:
    """GPX 1.1 with repeated links, extensions and descriptive fields at every level (E1)."""
    return b'''<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="battery" xmlns="http://www.topografix.com/GPX/1/1" xmlns:x="urn:x" xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v2">
<metadata><name>Rich</name><desc>Every level</desc><author><name>Ana</name><email id="ana" domain="example.com"/><link href="https://example.com/a?x=1&amp;y=2"/></author><copyright author="Ana"><year>2020</year><license>https://example.com/l</license></copyright><link href="https://example.com/m1"/><link href="https://example.com/m2?x=1&amp;y=2"/><time>2020-01-01T00:00:00Z</time><keywords>ridge, lake</keywords><extensions><x:meta>M</x:meta></extensions></metadata>
<wpt lat="12.0005" lon="-86.0"><ele>5</ele><time>2026-01-01T09:00:00Z</time><name>Spring</name><desc>water</desc><link href="https://example.com/w1?a=1&amp;b=2"><text>W &amp; 1</text><type>text/html</type></link><link href="https://example.com/w2"/><sym>Water Source</sym><type>poi</type><extensions><x:w k="1 &amp; 2">A &lt; B</x:w></extensions></wpt>
<rte><name>R</name><link href="https://example.com/r1"/><link href="https://example.com/r2"/><number>3</number><extensions><x:r>RR</x:r></extensions><rtept lat="12.0" lon="-86.0"><ele>1</ele><name>RP</name><link href="https://example.com/rp1"/><link href="https://example.com/rp2"/></rtept><rtept lat="12.01" lon="-86.0"/></rte>
<trk><name>T</name><link href="https://example.com/t1"/><link href="https://example.com/t2"/><number>4</number><extensions><x:t>TT</x:t></extensions><trkseg>
<trkpt lat="12.0" lon="-86.0"><ele>100</ele><time>2026-01-01T10:00:00Z</time><link href="https://example.com/p1"/><link href="https://example.com/p2"><text>P2</text></link><sat>7</sat><hdop>1.10</hdop><extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>120</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions></trkpt>
<trkpt lat="12.001" lon="-86.0"><ele>101</ele><time>2026-01-01T10:01:00Z</time><extensions><gpxtpx:TrackPointExtension><gpxtpx:hr>125</gpxtpx:hr></gpxtpx:TrackPointExtension></extensions></trkpt>
<trkpt lat="12.002" lon="-86.0"><ele>102</ele></trkpt>
<extensions><x:s>SS</x:s></extensions></trkseg></trk>
<extensions><x:root>G</x:root></extensions></gpx>'''


CASES['rich'] = case_rich


def case_empty_elements() -> bytes:
    """Empty <time>, <ele>, <name> and <desc>: valid files have them, and they hold no value."""
    points = meridian(6)
    points[1] = points[1].replace('</trkpt>', '<time></time></trkpt>')
    points[2] = '<trkpt lat="12.002" lon="-86.0"><ele/><time/></trkpt>'
    points[3] = points[3].replace('</trkpt>', '<time>2026-01-01T08:00:03Z</time></trkpt>')
    waypoints = (
        '<wpt lat="12.001" lon="-86.0"><ele></ele><time/><name></name><desc>No name</desc></wpt>'
        '<wpt lat="12.002" lon="-86.0"><name>No description</name><desc/></wpt>'
    )
    return gpx([[points]], waypoints=waypoints)


CASES['empty_elements'] = case_empty_elements


def case_gpx10_private() -> bytes:
    """GPX 1.0 private elements named like GPX ones, nested, and with a prefixed attribute."""
    private = '<ns1:ele>5</ns1:ele><ns1:time>noon</ns1:time>'
    points = [point.replace('<ele>', f'{private}<ele>') for point in meridian(6)]
    waypoints = (
        '<ns1:wpt lat="1" lon="2"/>'
        '<wpt lat="12.001" lon="-86.0"><ns1:name>Private</ns1:name><name>Spring</name>'
        '<ns1:data ns1:kind="water"><ns1:flow unit="l/s">2</ns1:flow></ns1:data></wpt>'
    )
    # ElementTree reserves prefixes such as ns1, so the export renames this one.
    source = gpx([[points]], waypoints=waypoints, version='1.0')
    return source.replace(b'<gpx ', b'<gpx xmlns:ns1="urn:x" ', 1)


CASES['gpx10_private'] = case_gpx10_private


def case_small_numbers() -> bytes:
    """Values below 0.0001 with many decimals, beside the equator and Greenwich."""
    points = [
        trkpt('0.000095315941237', '-0.000063428263518', '0.000012345678912'),
        trkpt('-0.00000098118765432', '0.0000005353412345', '-0.00000000001234'),
        trkpt('0.002', '1.028478e-6', '12.5'),
    ]
    waypoints = (
        '<wpt lat="0.000000123456789" lon="-0.000020851222333"><ele>0.00002302352123</ele>'
        '<hdop>0.0000123456789012</hdop><name>Zero</name></wpt>'
    )
    return gpx([[points]], waypoints=waypoints)


CASES['small_numbers'] = case_small_numbers


def _unqualified(name: str) -> str:
    """An element without a namespace, nested and nesting, as some programs write their data."""
    return f'<{name} xmlns="" k="1"><part>{name}</part><x:q><part>in x</part></x:q></{name}>'


def case_unusual_elements() -> bytes:
    """GPX 1.1 details that are empty, incomplete or without a namespace, at every level."""
    def extensions(name: str) -> str:
        return f'<extensions>{_unqualified(name)}<x:next>{name}</x:next></extensions>'

    empty = '<link href=""/>'
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="battery" xmlns="{NS11}" xmlns:x="urn:x">
<metadata><name>Unusual</name><author><name>Ana</name><email id="ana@home"/>{empty}</author>{empty}{extensions("meta")}</metadata>
<wpt lat="12.0005" lon="-86.0"><name>Spring</name>{empty}{extensions("w")}</wpt>
<rte><name>R</name>{empty}{extensions("r")}<rtept lat="12.0" lon="-86.0">{empty}{extensions("rp")}</rtept><rtept lat="12.01" lon="-86.0"/></rte>
<trk><name>T</name>{empty}{extensions("t")}<trkseg>
<trkpt lat="12.0" lon="-86.0"><ele>100</ele><link/>{extensions("p")}</trkpt>
<trkpt lat="12.001" lon="-86.0"><ele>101</ele><extensions><inherited>GPX</inherited><none xmlns=""><back xmlns="{NS11}">GPX</back></none></extensions></trkpt>
<trkpt lat="12.002" lon="-86.0"><ele>102</ele></trkpt>
{extensions("s")}</trkseg></trk>
{extensions("root")}</gpx>'''.encode()


CASES['unusual_elements'] = case_unusual_elements


def case_gpx10_no_namespace() -> bytes:
    """GPX 1.0 private elements without a namespace, at every level."""
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.0" creator="battery" xmlns="{NS10}" xmlns:x="urn:x">{_unqualified("root")}
<wpt lat="12.0005" lon="-86.0"><name>Spring</name>{_unqualified("w")}</wpt>
<rte><name>R</name>{_unqualified("r")}<rtept lat="12.0" lon="-86.0">{_unqualified("rp")}</rtept><rtept lat="12.01" lon="-86.0"/></rte>
<trk><name>T</name>{_unqualified("t")}<trkseg>
<trkpt lat="12.0" lon="-86.0"><ele>100</ele>{_unqualified("p")}<speed>1.5</speed></trkpt>
<trkpt lat="12.001" lon="-86.0"><ele>101</ele></trkpt>
<trkpt lat="12.002" lon="-86.0"><ele>102</ele></trkpt>
{_unqualified("s")}</trkseg></trk></gpx>'''.encode()


CASES['gpx10_no_namespace'] = case_gpx10_no_namespace


def _accented(name: str) -> str:
    """Letters that take two, three and four bytes in UTF-8."""
    return f'{name} Volc\u00e1n Ca\u00f1\u00f3n \u5c71 \U0001f97e'


def case_encoding_label() -> bytes:
    """GPX 1.1 saved in UTF-8 but labelled ISO-8859-1, with accented links at every level."""
    def links(name: str) -> str:
        text = _accented(name)
        return ''.join(f'<link href="https://example.com/{n}/{text}"><text>{n} {text}</text></link>' for n in (1, 2))

    def extensions(name: str) -> str:
        return f'<extensions><x:{name} k="{_accented(name)}">{_accented(name)}</x:{name}></extensions>'

    return f'''<?xml version="1.0" encoding="ISO-8859-1"?>
<gpx version="1.1" creator="battery" xmlns="{NS11}" xmlns:x="urn:x">
<metadata><name>{_accented("File")}</name>{links("meta")}{extensions("meta")}</metadata>
<wpt lat="12.0005" lon="-86.0"><name>{_accented("Spring")}</name>{links("w")}{extensions("w")}</wpt>
<rte><name>{_accented("Route")}</name>{links("r")}{extensions("r")}<rtept lat="12.0" lon="-86.0">{links("rp")}</rtept><rtept lat="12.01" lon="-86.0"/></rte>
<trk><name>{_accented("Track")}</name>{links("t")}{extensions("t")}<trkseg>
<trkpt lat="12.0" lon="-86.0"><ele>100</ele>{links("p")}{extensions("p")}</trkpt>
<trkpt lat="12.001" lon="-86.0"><ele>101</ele></trkpt>
<trkpt lat="12.002" lon="-86.0"><ele>102</ele></trkpt>
</trkseg></trk>
{extensions("root")}</gpx>'''.encode()


CASES['encoding_label'] = case_encoding_label


def case_gpx10_encoding_label() -> bytes:
    """GPX 1.0 saved in UTF-8 but labelled ISO-8859-1, with accented private elements at every level."""
    def private(name: str) -> str:
        return f'<x:{name} k="{_accented(name)}">{_accented(name)}</x:{name}>'

    return f'''<?xml version="1.0" encoding="ISO-8859-1"?>
<gpx version="1.0" creator="battery" xmlns="{NS10}" xmlns:x="urn:x">{private("root")}
<wpt lat="12.0005" lon="-86.0"><name>{_accented("Spring")}</name>{private("w")}</wpt>
<rte><name>{_accented("Route")}</name>{private("r")}<rtept lat="12.0" lon="-86.0">{private("rp")}</rtept><rtept lat="12.01" lon="-86.0"/></rte>
<trk><name>{_accented("Track")}</name>{private("t")}<trkseg>
<trkpt lat="12.0" lon="-86.0"><ele>100</ele>{private("p")}<speed>1.5</speed></trkpt>
<trkpt lat="12.001" lon="-86.0"><ele>101</ele></trkpt>
<trkpt lat="12.002" lon="-86.0"><ele>102</ele></trkpt>
{private("s")}</trkseg></trk></gpx>'''.encode()


CASES['gpx10_encoding_label'] = case_gpx10_encoding_label
