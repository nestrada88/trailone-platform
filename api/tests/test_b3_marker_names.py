"""B3: marker names are unique and state the real distance for any step size.

Whole-km steps keep the KM001 format; fractional steps use as many decimals as the
step needs (0.5 -> KM000.5, 0.25 -> KM000.25, 2.5 -> KM002.5).
"""

from __future__ import annotations

import gpxpy.gpx
import pytest
from app.services.gpx_processing import generate_waypoints


def markers(step: float, n: int = 101) -> list[tuple[str, str]]:
    # n - 1 steps of about 110.6 m (geodesic at 12 deg N)
    points = [gpxpy.gpx.GPXTrackPoint(12 + i * 0.001, -86.0, elevation=100) for i in range(n)]
    return [
        (w.name, w.description)
        for w in generate_waypoints(points, 'ABC', step, distance_method='geodesic')
        if '_KM' in w.name
    ]


def test_whole_km_step_keeps_existing_format():
    found = markers(1)
    assert [n for n, _ in found] == [f'ABC_KM{i:03d}' for i in range(1, 12)]
    assert found[0][1] == '1 km Marker'


@pytest.mark.parametrize(
    'step, first_names, first_description',
    [
        (0.5, ['ABC_KM000.5', 'ABC_KM001.0', 'ABC_KM001.5'], '0.5 km Marker'),
        (0.25, ['ABC_KM000.25', 'ABC_KM000.50', 'ABC_KM000.75', 'ABC_KM001.00'], '0.25 km Marker'),
        (2.5, ['ABC_KM002.5', 'ABC_KM005.0', 'ABC_KM007.5', 'ABC_KM010.0'], '2.5 km Marker'),
        (0.1, ['ABC_KM000.1', 'ABC_KM000.2', 'ABC_KM000.3'], '0.1 km Marker'),
    ],
)
def test_fractional_steps_use_decimal_km(step, first_names, first_description):
    found = markers(step)
    assert [n for n, _ in found[: len(first_names)]] == first_names
    assert found[0][1] == first_description


@pytest.mark.parametrize('step', [0.1, 0.3, 0.5, 0.7, 0.75, 1.5, 2.5, 0.125])
def test_names_are_unique_and_match_k_times_step(step):
    found = markers(step, n=500)  # about 55 km
    names = [n for n, _ in found]
    assert len(names) == len(set(names))
    for k, (name, description) in enumerate(found, start=1):
        value = float(name.split('_KM')[1])
        assert value == pytest.approx(k * step, abs=1e-9), (name, k)
        assert float(description.split(' km')[0]) == pytest.approx(k * step, abs=1e-9)
