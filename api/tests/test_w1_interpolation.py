"""W1: markers lie on the path the distance method measures.

Independent checks: GeographicLib's Inverse (geodesic) and a plain haversine (sphere)
measure p1->marker and marker->p2; both must equal the fraction of the pair's length.
"""

from __future__ import annotations

import itertools
import random

import battery
import pytest
from geographiclib.geodesic import Geodesic

from app.services.gpx_processing import intermediate_position

GEO = Geodesic.WGS84
TOL_M = 1e-6  # a micrometre: same mathematics, different code path


def hav(lat1, lon1, lat2, lon2):
    return battery.haversine_3d((lat1, lon1, None), (lat2, lon2, None))


PAIRS = [
    ('short, tropics', (12.0, -86.0), (12.0001, -86.0001)),
    ('1 km, mid-latitude', (45.0, 7.0), (45.009, 7.0)),
    ('50 km diagonal', (60.0, 10.0), (60.3, 10.6)),
    ('across 180', (10.0, 179.9999), (10.0, -179.9999)),
    ('across 180, south', (-40.0, -179.99), (-40.01, 179.99)),
    ('near the north pole', (89.9999, 0.0), (89.9999, 90.0)),
    ('over the north pole', (89.9, 0.0), (89.9, 180.0)),
    ('near the south pole', (-89.99, -45.0), (-89.99, 135.0)),
    ('along the equator', (0.0, -0.5), (0.0, 0.5)),
    ('along a meridian', (-30.0, 20.0), (-29.0, 20.0)),
]
FRACTIONS = [1e-9, 0.1, 0.25, 0.5, 0.731, 0.999999]


@pytest.mark.parametrize('name,a,b', PAIRS)
@pytest.mark.parametrize('f', FRACTIONS)
def test_geodesic_marker_is_on_the_geodesic(name, a, b, f):
    total = GEO.Inverse(*a, *b)['s12']
    lat, lon = intermediate_position(*a, *b, f, 'geodesic')
    assert -90 <= lat <= 90 and -180 <= lon <= 180
    assert GEO.Inverse(*a, lat, lon)['s12'] == pytest.approx(f * total, abs=TOL_M)
    assert GEO.Inverse(lat, lon, *b)['s12'] == pytest.approx((1 - f) * total, abs=TOL_M)


@pytest.mark.parametrize('name,a,b', PAIRS)
@pytest.mark.parametrize('f', FRACTIONS)
def test_haversine_marker_is_on_the_great_circle(name, a, b, f):
    total = hav(*a, *b)
    lat, lon = intermediate_position(*a, *b, f, 'haversine')
    assert -90 <= lat <= 90 and -180 <= lon <= 180
    assert hav(*a, lat, lon) == pytest.approx(f * total, abs=TOL_M)
    assert hav(lat, lon, *b) == pytest.approx((1 - f) * total, abs=TOL_M)


@pytest.mark.parametrize('method', ['geodesic', 'haversine'])
def test_over_the_pole_passes_through_it(method):
    lat, _ = intermediate_position(89.9, 0.0, 89.9, 180.0, 0.5, method)
    assert lat == pytest.approx(90.0, abs=1e-9)


@pytest.mark.parametrize('method', ['geodesic', 'haversine'])
def test_end_points_and_vertical_pairs(method):
    assert intermediate_position(12.0, -86.0, 12.1, -86.0, 0.0, method) == (12.0, -86.0)
    assert intermediate_position(12.0, -86.0, 12.1, -86.0, 1.0, method) == (12.1, -86.0)
    # same horizontal position, only the elevation differs: the marker stays there
    lat, lon = intermediate_position(12.0, -86.0, 12.0, -86.0, 0.4, method)
    assert (lat, lon) == pytest.approx((12.0, -86.0), abs=1e-12)


@pytest.mark.parametrize('method', ['geodesic', 'haversine'])
def test_ordinary_tracks_move_by_less_than_a_millimetre(method):
    """For GPS-spaced points the old linear result and the new one differ by < 1 mm."""
    rnd = random.Random(7)
    worst = 0.0
    for _ in range(2000):
        lat, lon = rnd.uniform(-70, 70), rnd.uniform(-179, 179)
        b = (lat + rnd.uniform(-0.001, 0.001), lon + rnd.uniform(-0.001, 0.001))  # up to ~150 m
        f = rnd.random()
        new = intermediate_position(lat, lon, *b, f, method)
        old = (lat + f * (b[0] - lat), lon + f * (b[1] - lon))
        worst = max(worst, GEO.Inverse(*new, *old)['s12'])
    assert worst < 1e-3, worst


def test_invalid_method_is_refused():
    from app.core.exceptions import GPXProcessingError

    with pytest.raises(GPXProcessingError):
        intermediate_position(0, 0, 1, 1, 0.5, 'manhattan')


def test_generated_markers_lie_on_the_track_near_the_pole():
    from fastapi.testclient import TestClient

    from app.main import app

    response = TestClient(app).post(
        '/v1/gpx/generate-waypoints',
        files={'file': ('t.gpx', battery.case_near_pole(), 'application/gpx+xml')},
        data={'trail_prefix': 'POL', 'step_size': '0.005', 'distance_method': 'geodesic'},
    )
    assert response.status_code == 200
    import xml.etree.ElementTree as ET

    ns = '{http://www.topografix.com/GPX/1/1}'
    root = ET.fromstring(response.content)
    pts = [(float(p.get('lat')), float(p.get('lon'))) for p in root.iter(f'{ns}trkpt')]
    for wpt in root.findall(f'{ns}wpt'):
        m = (float(wpt.get('lat')), float(wpt.get('lon')))
        # on one of the two geodesic pieces of the track
        excess = min(
            GEO.Inverse(*a, *m)['s12'] + GEO.Inverse(*m, *b)['s12'] - GEO.Inverse(*a, *b)['s12']
            for a, b in itertools.pairwise(pts)
        )
        assert excess < 1e-6, (wpt.findtext(f'{ns}name'), excess)
