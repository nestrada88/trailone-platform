"""B2/B13: the gap between track segments is not distance and not ascent/descent.

Markers keep counting across segments: the gap is skipped, not restarted.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from app.main import app
from fastapi.testclient import TestClient

GPX11 = '{http://www.topografix.com/GPX/1/1}'
SEGMENT_POINTS = 50  # 49 steps of 0.001 deg latitude, about 5.45 km per segment


def segment(lat0: float, ele0: int) -> str:
    points = ''.join(
        f'<trkpt lat="{lat0 + i * 0.001:.6f}" lon="-86.000000"><ele>{ele0 + i}</ele></trkpt>'
        for i in range(SEGMENT_POINTS)
    )
    return f'<trkseg>{points}</trkseg>'


def two_segment_gpx() -> bytes:
    # Segment 2 starts about 105 km north of where segment 1 ends, 351 m higher.
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" creator="t" xmlns="http://www.topografix.com/GPX/1/1">'
        f'<trk>{segment(12.0, 100)}{segment(13.0, 500)}</trk></gpx>'
    ).encode()


def markers(step_size: str) -> list[tuple[str, float]]:
    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', two_segment_gpx(), 'application/gpx+xml')},
        data={'trail_prefix': 'ABC', 'step_size': step_size},
    )
    assert response.status_code == 200, response.text
    root = ET.fromstring(response.content)
    return [
        (w.findtext(f'{GPX11}name'), float(w.get('lat')))
        for w in root.findall(f'{GPX11}wpt')
    ]


def test_gap_is_not_counted_and_markers_continue_across_segments():
    found = markers('1')
    km = [name for name, _ in found if '_KM' in name]
    # Two segments of about 5.45 km: 10 whole-km markers, not about 115.
    assert km == [f'ABC_KM{i:02d}' for i in range(1, 11)]
    lat = dict(found)
    assert lat['ABC_KM05'] < 12.05  # still in segment 1
    assert lat['ABC_KM06'] > 13.0  # continues in segment 2, no restart
    # Halfway of about 10.9 km lies at the end of segment 1 / start of segment 2,
    # never in the gap between them.
    assert lat['ABC_HLF'] <= 12.049 or lat['ABC_HLF'] >= 13.0


def test_markers_never_fall_inside_the_gap():
    for name, latitude in markers('0.5'):
        assert not (12.049 + 1e-6 < latitude < 13.0 - 1e-6), (name, latitude)


def test_ascent_and_descent_exclude_the_gap():
    response = TestClient(app).post(
        '/v1/gpx/analyze', files={'file': ('t.gpx', two_segment_gpx(), 'application/gpx+xml')}
    )
    assert response.status_code == 200, response.text
    stats = response.json()['elevation_statistics']
    assert stats['total_ascent'] == 98.0  # 49 + 49, not + 351 across the gap
    assert stats['total_descent'] == 0.0
    assert stats['min_elevation'] == 100.0 and stats['max_elevation'] == 549.0
