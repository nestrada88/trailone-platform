"""Step-verification battery, server side: /analyze reports what the file contains,
its distances agree with independent references, and the Configure estimate formula
(markers = largest k with k * step <= distance, plus fixed points) matches generation.

Outlier cases live in battery.py.
"""

from __future__ import annotations

import math
import random
import xml.etree.ElementTree as ET

import battery
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.gpx_processing import AUTO_METHOD_THRESHOLD

CLIENT = TestClient(app)
GPX = '{http://www.topografix.com/GPX/1/1}'
TOTAL_TOLERANCE_REL = 1e-4  # 0.01 % (decision D2)
REFERENCE_ABS_M = 1e-6  # same formula, same order: agreement to a micrometre


def analyze(content: bytes, path: str = '/v1/gpx/analyze') -> dict:
    response = CLIENT.post(path, files={'file': ('t.gpx', content, 'application/gpx+xml')})
    assert response.status_code == 200, response.text
    return response.json()


def generate(content: bytes, step: str, method: str = 'auto', prefix: str = 'BAT'):
    response = CLIENT.post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', content, 'application/gpx+xml')},
        data={'trail_prefix': prefix, 'step_size': step, 'distance_method': method},
    )
    return response


def source_segments(content: bytes) -> list[list[tuple]]:
    root = ET.fromstring(content)
    ns = root.tag[:-len('gpx')]  # private elements may have the same local names
    segments = []
    for seg in root.iter():
        if seg.tag == f'{ns}trkseg':
            pts = []
            for p in seg:
                if p.tag != f'{ns}trkpt':
                    continue
                ele = next((c.text for c in p if c.tag == f'{ns}ele'), None)
                pts.append((float(p.get('lat')), float(p.get('lon')), None if ele is None else float(ele)))
            if pts:
                segments.append(pts)
    return segments


def reference_total(content: bytes, method: str) -> tuple[float, float]:
    fn = battery.haversine_3d if method == 'haversine' else battery.geodesic_3d
    segs = source_segments(content)
    total = sum(fn(s[i - 1], s[i]) for s in segs for i in range(1, len(s)))
    gaps = sum(fn(segs[i - 1][-1], segs[i][0]) for i in range(1, len(segs)))
    return total, gaps


def expected_markers(total_m: float, step_km: float) -> int:
    """Largest k with k * step_m <= total_m, computed as generation compares it."""
    step_m = step_km * 1000
    k = int(total_m // step_m) if step_m > 0 else 0
    while (k + 1) * step_m <= total_m:
        k += 1
    while k > 0 and k * step_m > total_m:
        k -= 1
    return k


def expected_total_waypoints(report: dict, step_km: float, method: str) -> int:
    resolved = report['distance']['auto_method'] if method == 'auto' else method
    total = report['distance'][resolved]['total_distance_m']
    fixed = 2 + (1 if total > 0 else 0) + (2 if report['points_with_elevation'] else 0)
    return expected_markers(total, step_km) + fixed


# --- report fields per outlier case -----------------------------------------------------

@pytest.mark.parametrize('name', sorted(battery.CASES))
@pytest.mark.parametrize('method', ['haversine', 'geodesic'])
def test_distance_matches_independent_reference(name, method):
    content = battery.CASES[name]()
    report = analyze(content)
    total, gaps = reference_total(content, method)
    measure = report['distance'][method]
    assert measure['total_distance_m'] == pytest.approx(total, abs=REFERENCE_ABS_M)
    assert measure['gap_distance_m'] == pytest.approx(gaps, abs=REFERENCE_ABS_M)
    assert report['distance']['gap_count'] == len(source_segments(content)) - 1


@pytest.mark.parametrize('name', sorted(battery.CASES))
def test_source_facts_match_the_file(name):
    content = battery.CASES[name]()
    report = analyze(content)
    pts = [p for s in source_segments(content) for p in s]
    assert report['total_points'] == len(pts)
    assert report['points_with_elevation'] == sum(1 for p in pts if p[2] is not None)
    assert report['start_point'] == {'latitude': pts[0][0], 'longitude': pts[0][1], 'elevation': pts[0][2]}
    assert report['end_point'] == {'latitude': pts[-1][0], 'longitude': pts[-1][1], 'elevation': pts[-1][2]}
    assert report['bounds'] == {
        'min_latitude': min(p[0] for p in pts), 'min_longitude': min(p[1] for p in pts),
        'max_latitude': max(p[0] for p in pts), 'max_longitude': max(p[1] for p in pts),
    }
    root = ET.fromstring(content)
    assert report['source_waypoints'] == len(root.findall(root.tag[:-len('gpx')] + 'wpt'))
    if report['points_with_elevation'] == 0:
        assert report['elevation_statistics'] is None


@pytest.mark.parametrize('name', sorted(battery.CASES))
def test_elevation_endpoint_is_identical(name):
    content = battery.CASES[name]()
    assert analyze(content, '/v1/gpx/elevation') == analyze(content)


def test_partial_elevation_is_counted():
    report = analyze(battery.case_partial_elevation())
    assert (report['points_with_elevation'], report['total_points']) == (20, 30)


def test_times_are_utc_and_backward_steps_counted():
    report = analyze(battery.case_times())
    assert report['time'] == {
        'points_with_time': 4,
        'first': '2026-01-01T10:00:00.250000Z',
        'last': '2026-01-01T10:00:10Z',
        'backward_steps': 1,  # 10:00:03 after 10:00:05
    }
    assert analyze(battery.case_two_points())['time'] is None


def test_backward_steps_below_a_millisecond_are_counted():
    """The times are read to the microsecond; further digits are cut, not rounded."""
    assert analyze(battery.case_microsecond_times())['time'] == {
        'points_with_time': 7,
        'first': '2026-01-01T10:00:00.000500Z',
        'last': '2026-01-01T10:00:01.000001Z',
        'backward_steps': 2,
    }


def test_source_waypoints_counted():
    assert analyze(battery.case_source_waypoints())['source_waypoints'] == 2


def test_zero_length_track():
    report = analyze(battery.case_zero_length())
    assert report['distance']['haversine']['total_distance_m'] == 0
    assert report['distance']['geodesic']['total_distance_m'] == 0


def test_antimeridian_distance_is_short():
    report = analyze(battery.case_antimeridian())
    # Two steps of 0.0002 deg longitude at 10 deg N (about 21.9 m each), not 40,000 km.
    assert 40 < report['distance']['geodesic']['total_distance_m'] < 50
    assert 40 < report['distance']['haversine']['total_distance_m'] < 50


# --- auto threshold (50,000 points) -------------------------------------------------------

def test_auto_threshold_boundary():
    at = analyze(battery.case_points(AUTO_METHOD_THRESHOLD))
    above = analyze(battery.case_points(AUTO_METHOD_THRESHOLD + 1))
    assert at['distance']['auto_method'] == 'geodesic' and at['distance']['geodesic'] is not None
    assert above['distance']['auto_method'] == 'haversine' and above['distance']['geodesic'] is None


def test_maximum_size_track_is_reported():
    report = analyze(battery.case_points(200_000))
    assert report['total_points'] == 200_000
    assert report['distance']['geodesic'] is None
    assert report['distance']['haversine']['total_distance_m'] > 0


# --- analysis distance == generation distance (bit for bit) -------------------------------

@pytest.mark.parametrize('name', sorted(set(battery.CASES) - {'zero_length'}))
@pytest.mark.parametrize('method', ['auto', 'geodesic', 'haversine'])
def test_generation_reports_the_analysis_distance(name, method):
    content = battery.CASES[name]()
    report = analyze(content)
    response = generate(content, '0.5', method)
    assert response.status_code == 200, response.text
    resolved = report['distance']['auto_method'] if method == 'auto' else method
    assert response.headers['X-Distance-Method'] == resolved
    assert float(response.headers['X-Total-Distance-M']) == report['distance'][resolved]['total_distance_m']


# --- Configure estimate formula == actual generation ---------------------------------------

STEPS = ['0.1', '0.25', '0.3', '0.5', '1', '1.1', '2.5', '0.123456']


@pytest.mark.parametrize('name', sorted(battery.CASES))
@pytest.mark.parametrize('step', STEPS)
def test_estimate_equals_generated_count(name, step):
    content = battery.CASES[name]()
    report = analyze(content)
    response = generate(content, step)
    assert response.status_code == 200, response.text
    assert int(response.headers['X-Waypoints-Generated']) == expected_total_waypoints(report, float(step), 'auto')


@pytest.mark.parametrize('seed', range(40))
def test_estimate_equals_generated_count_random_tracks(seed):
    content = battery.random_track(seed)
    report = analyze(content)
    rnd = random.Random(seed)
    for method in ('geodesic', 'haversine'):
        step = round(rnd.uniform(0.05, 3.0), rnd.randint(0, 4)) or 0.05
        response = generate(content, repr(step), method)
        assert response.status_code == 200, response.text
        assert int(response.headers['X-Waypoints-Generated']) == expected_total_waypoints(report, step, method)
        assert float(response.headers['X-Total-Distance-M']) == report['distance'][method]['total_distance_m']


def test_exact_multiple_places_the_last_marker():
    content = battery.case_exact_multiple()
    report = analyze(content)
    total = report['distance']['geodesic']['total_distance_m']
    step_km = total / 1000 / 4  # four markers, the last one exactly at the end
    response = generate(content, repr(step_km), 'geodesic')
    assert response.status_code == 200, response.text
    assert int(response.headers['X-Waypoints-Generated']) == expected_total_waypoints(report, step_km, 'geodesic')


def test_cap_boundary_estimate():
    """The estimate predicts the 5,000-waypoint cap: exactly at it passes, one above fails."""
    content = battery.case_exact_multiple()
    report = analyze(content)
    total = report['distance']['geodesic']['total_distance_m']
    fixed = 5  # TH, TE, MP, HE, LE
    room = 5000 - fixed
    at_cap = math.ceil(total / room) / 1000  # the minimum step the API itself suggests
    assert expected_total_waypoints(report, at_cap, 'geodesic') <= 5000
    assert generate(content, repr(at_cap), 'geodesic').status_code == 200
    over = (total / (room + 1)) / 1000
    assert expected_total_waypoints(report, over, 'geodesic') > 5000
    assert generate(content, repr(over), 'geodesic').status_code == 400


# --- W1: markers across 180 degrees (was a known defect) -------------------------------------

@pytest.mark.parametrize('method', ['geodesic', 'haversine'])
def test_antimeridian_markers_lie_on_the_track(method):
    response = generate(battery.case_antimeridian(), '0.01', method)
    assert response.status_code == 200
    root = ET.fromstring(response.content)
    for wpt in root.findall(f'{GPX}wpt'):
        assert abs(float(wpt.get('lon'))) > 179.999, wpt.findtext(f'{GPX}name')


# --- defect found by this battery: cap check vs placement loop -----------------------------

def test_cap_check_counts_markers_like_the_placement_loop():
    """total // step said 4995 while 4996 * step rounds to the total, so the loop placed
    4996 markers and the response carried 5,001 waypoints, one over the cap."""
    from app.services.gpx_processing import count_distance_markers

    total, step = 11062.720533084492, 2.2143155590641497
    assert total // step == 4995 and 4996 * step <= total
    assert count_distance_markers(total, step) == 4996
    assert count_distance_markers(0.0, step) == 0
    assert count_distance_markers(10.0, 2.5) == 4
    assert count_distance_markers(9.999, 2.5) == 3


def test_limits_reflect_settings(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv('TRAILONE_MAX_GENERATED_WAYPOINTS', '1234')
    monkeypatch.setenv('TRAILONE_REVERSE_GEOCODE_MAX_WAYPOINTS', '17')
    get_settings.cache_clear()
    try:
        limits = analyze(battery.case_two_points())['limits']
    finally:
        get_settings.cache_clear()
    assert limits['max_generated_waypoints'] == 1234
    assert limits['reverse_geocode_max_waypoints'] == 17
    assert limits['reverse_geocode_min_interval_s'] == 1.0
    assert limits['reverse_geocode_time_budget_s'] == 240.0
